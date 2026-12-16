"""
    A small alert checker: probes the services every 30 seconds, evaluates the
    rules below, and posts to a Slack channel when an alert starts and when
    it clears. One process, no database; run it next to the services (on the
    VM, with systemd or `nohup`) or from a teammate's laptop through a tunnel.

        export ALERT_SLACK_WEBHOOK_URL=...      # a Slack incoming webhook; a secret
        python -m scripts.observability.alerts
        python -m scripts.observability.alerts --dry-run --duration 300   # print only

    Every start and clear is also appended to --evidence as one JSON line
    (time, rule, state, whether Slack accepted it). The webhook URL is never
    printed or written.

    With --dry-run nothing is sent and every line says delivered=false: that is
    not proof of delivery.
"""

import argparse
import json
import os
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests

from scripts.observability import promtext

ROOT = Path(__file__).resolve().parents[2]
WINDOW_SECONDS = 300


@dataclass
class Probe:
    """One reading of both services."""

    at: float
    api_up: bool
    agent_up: bool
    api_metrics: dict | None
    agent_metrics: dict | None


@dataclass(frozen=True)
class Rule:
    name: str
    severity: str
    owner: str
    summary: str
    first_action: str
    # Returns True (firing), False (fine) or None (not enough data: keep the
    # current state; missing data is never treated as recovery).
    check: Callable[[list[Probe]], bool | None]


def _last(probes: list[Probe], n: int) -> list[Probe] | None:
    return probes[-n:] if len(probes) >= n else None


def down_for_three(attr: str) -> Callable[[list[Probe]], bool | None]:
    def check(probes: list[Probe]) -> bool | None:
        if probes and getattr(probes[-1], attr):
            return False
        last = _last(probes, 3)
        if last is None:
            return None
        return not any(getattr(p, attr) for p in last)
    return check


def _window(probes: list[Probe], attr: str) -> dict | None:
    """Counter increase over the window: last reading minus the oldest one in it."""
    readings = [p for p in probes if getattr(p, attr) is not None and p.at >= probes[-1].at - WINDOW_SECONDS]
    if len(readings) < 2:
        return None
    return promtext.delta(getattr(readings[0], attr), getattr(readings[-1], attr))


def api_error_rate(probes: list[Probe]) -> bool | None:
    window = _window(probes, "api_metrics")
    if window is None:
        return None

    def product(labels: dict) -> bool:
        return labels.get("kind") != "health"

    total = promtext.total(window, "docstore_api_requests_total", product)
    if total < 20:
        return False  # too little traffic to judge: below the minimum sample
    errors = promtext.total(window, "docstore_api_requests_total",
                            lambda lb: product(lb) and lb.get("status_class") == "5xx")
    return errors / total > 0.05


def agent_failures(probes: list[Probe]) -> bool | None:
    window = _window(probes, "agent_metrics")
    if window is None:
        return None
    failed = promtext.total(window, "docstore_agent_runs_terminal_total", lambda lb: lb.get("outcome") == "failed")
    return failed >= 3


def provider_failures(probes: list[Probe]) -> bool | None:
    window = _window(probes, "api_metrics")
    if window is None:
        return None
    bad = promtext.total(window, "docstore_provider_calls_total", lambda lb: lb.get("outcome") in ("error", "unknown"))
    return bad >= 5


def telemetry_missing(probes: list[Probe]) -> bool | None:
    last = _last(probes, 3)
    if last is None:
        return None
    # Only when the service answers its health check but not /metrics: a
    # service that is down is already its own alert.
    return all(p.api_up and p.api_metrics is None for p in last) or \
        all(p.agent_up and p.agent_metrics is None for p in last)


RULES = [
    Rule("api_unavailable", "critical", "Yashwanth (VM, container) / Shini (API)",
         "The execution API failed 3 health checks in a row",
         "docs/runbooks/observability.md#api-unavailable", down_for_three("api_up")),
    Rule("agent_unavailable", "critical", "Annie",
         "The agent service failed 3 health checks in a row",
         "docs/runbooks/observability.md#agent-unavailable", down_for_three("agent_up")),
    Rule("api_errors_high", "warning", "Shini",
         "More than 5 % of API requests (health checks excluded) failed with 5xx over 5 minutes, at least 20 requests",
         "docs/runbooks/observability.md#api-errors-high", api_error_rate),
    Rule("agent_failures", "warning", "Annie",
         "3 or more agent runs failed in 5 minutes (model or sign-in failures)",
         "docs/runbooks/observability.md#agent-failures", agent_failures),
    Rule("provider_failures", "warning", "Shini (workflows), then the provider's owner in DESIGN.md",
         "5 or more provider calls failed or ended uncertain in 5 minutes",
         "docs/runbooks/observability.md#provider-failures", provider_failures),
    Rule("telemetry_missing", "info", "Annie",
         "A service answers /health but its /metrics could not be read 3 times in a row",
         "docs/runbooks/observability.md#telemetry-missing", telemetry_missing),
]


@dataclass
class Evaluator:
    rules: list[Rule]
    firing: set[str] = field(default_factory=set)

    def step(self, probes: list[Probe]) -> list[tuple[Rule, str]]:
        """The rules that changed state: (rule, "firing" | "resolved")."""
        changes = []
        for rule in self.rules:
            result = rule.check(probes)
            if result is True and rule.name not in self.firing:
                self.firing.add(rule.name)
                changes.append((rule, "firing"))
            elif result is False and rule.name in self.firing:
                self.firing.discard(rule.name)
                changes.append((rule, "resolved"))
        return changes


def message(rule: Rule, state: str, release: str, at: str, interval: int = 30) -> str:
    if state == "firing":
        return (f"ALERT {rule.severity.upper()} `{rule.name}` started {at}\n"
                f"{rule.summary} (checked every {interval} s).\nRelease `{release}`. Owner: {rule.owner}.\n"
                f"First step: {rule.first_action}")
    return f"RESOLVED `{rule.name}` cleared {at}. Release `{release}`."


def send_slack(text: str) -> tuple[bool, int | None]:
    url = os.getenv("ALERT_SLACK_WEBHOOK_URL")
    if not url:
        return False, None
    try:
        response = requests.post(url, json={"text": text}, timeout=10)
        return response.status_code == 200, response.status_code
    except requests.RequestException:
        return False, None


def probe(api: str, agent: str) -> Probe:
    def up(url: str) -> bool:
        try:
            return requests.get(url, timeout=5).status_code == 200
        except requests.RequestException:
            return False

    def metrics(url: str) -> dict | None:
        try:
            response = requests.get(url, timeout=5)
            return promtext.parse(response.text) if response.status_code == 200 else None
        except requests.RequestException:
            return None

    return Probe(time.time(), up(f"{api}/health"), up(f"{agent}/health"),
                 metrics(f"{api}/metrics"), metrics(f"{agent}/metrics"))


def release_of(p: Probe) -> str:
    for metrics in (p.api_metrics, p.agent_metrics):
        if metrics:
            values = promtext.label_values(metrics, "docstore_build_info", "release")
            if values:
                return values[0]
    return "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default=os.getenv("OBS_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--agent", default=os.getenv("OBS_AGENT_URL", "http://127.0.0.1:8001"))
    parser.add_argument("--interval", type=int, default=30)
    parser.add_argument("--duration", type=int, default=0, help="stop after this many seconds (0 = run until stopped)")
    parser.add_argument("--dry-run", action="store_true", help="print alerts instead of posting them")
    parser.add_argument("--evidence", default=str(ROOT / "docs" / "evidence" / "observability" / "alerts.jsonl"))
    args = parser.parse_args()

    if not args.dry_run and not os.getenv("ALERT_SLACK_WEBHOOK_URL"):
        raise SystemExit("Set ALERT_SLACK_WEBHOOK_URL, or use --dry-run.")

    evaluator = Evaluator(RULES)
    probes: deque[Probe] = deque(maxlen=max(4, WINDOW_SECONDS // args.interval + 2))
    stop_at = time.time() + args.duration if args.duration else None
    evidence = Path(args.evidence)
    evidence.parent.mkdir(parents=True, exist_ok=True)
    print(f"Checking every {args.interval} s. Rules: {', '.join(r.name for r in RULES)}")

    while stop_at is None or time.time() < stop_at:
        current = probe(args.api.rstrip("/"), args.agent.rstrip("/"))
        probes.append(current)
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        print(f"{at} api={'up' if current.api_up else 'DOWN'} agent={'up' if current.agent_up else 'DOWN'} "
              f"firing={sorted(evaluator.firing) or '-'}", flush=True)
        for rule, state in evaluator.step(list(probes)):
            text = message(rule, state, release_of(current), at, args.interval)
            delivered, status = (False, None) if args.dry_run else send_slack(text)
            print(f"  {state.upper()} {rule.name} delivered={delivered}", flush=True)
            with evidence.open("a") as log:
                log.write(json.dumps({"time": at, "rule": rule.name, "severity": rule.severity, "state": state,
                                      "release": release_of(current), "delivered": delivered,
                                      "slack_status": status, "dry_run": args.dry_run}) + "\n")
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
