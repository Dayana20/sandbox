"""
    The operations view: one screen with health, traffic, errors, latency,
    agent outcomes, model usage, providers and memory, read from the two
    services' /health and /metrics routes. Nothing to install and nothing
    running on the VM besides the services themselves.

        python -m scripts.observability.status                      # last 30 s
        python -m scripts.observability.status --window 300          # last 5 min
        python -m scripts.observability.status --window 0            # since start
        python -m scripts.observability.status --markdown docs/evidence/observability/status.md

    With --window N it reads the metrics twice, N seconds apart, and shows
    what happened in between. Rates with no traffic show "no traffic", never
    100 %. A service that does not answer shows UNKNOWN, never healthy.

    On the VM, run it against the loopback ports (the defaults). Through the
    gateway, set OBS_AUTHORIZATION to the login header; it is sent and never
    printed.
"""

import argparse
import glob
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from scripts.observability import promtext

ROOT = Path(__file__).resolve().parents[2]


def fetch(url: str, timeout: float = 5) -> tuple[int | None, str]:
    headers = {}
    if os.getenv("OBS_AUTHORIZATION"):
        headers["Authorization"] = os.environ["OBS_AUTHORIZATION"]
    try:
        response = requests.get(url, headers=headers, timeout=timeout)
        return response.status_code, response.text
    except requests.RequestException as exc:
        return None, type(exc).__name__


def read_metrics(base: str) -> dict | None:
    status, text = fetch(f"{base}/metrics")
    return promtext.parse(text) if status == 200 else None


def pct(part: float, whole: float) -> str:
    return "no traffic" if whole <= 0 else f"{100 * part / whole:.1f} %"


def ms(seconds: float | None) -> str:
    return "-" if seconds is None else f"{seconds * 1000:.0f} ms"


def health_line(name: str, base: str, path: str) -> str:
    status, _ = fetch(f"{base}{path}")
    state = "UP" if status == 200 else ("UNKNOWN (no answer)" if status is None else f"DOWN ({status})")
    return f"{name:<8} {path:<14} {state}"


def report(api: str, agent: str, window: int) -> str:
    out: list[str] = []
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    first_api, first_agent = read_metrics(api), read_metrics(agent)
    if window > 0:
        time.sleep(window)
    api_m, agent_m = read_metrics(api), read_metrics(agent)
    if window > 0 and first_api is not None and api_m is not None:
        api_w = promtext.delta(first_api, api_m)
    else:
        api_w = api_m
    if window > 0 and first_agent is not None and agent_m is not None:
        agent_w = promtext.delta(first_agent, agent_m)
    else:
        agent_w = agent_m
    span = f"last {window} s" if window > 0 else "since each process started"

    out.append(f"# Operations view, {now} ({span})")
    out.append("")
    out.append("## Overview")
    out.append("```")
    out.append(health_line("api", api, "/health"))
    out.append(health_line("agent", agent, "/health"))
    out.append(health_line("agent", agent, "/health/ready"))
    for name, metrics in (("api", api_m), ("agent", agent_m)):
        if metrics is None:
            out.append(f"{name:<8} metrics        UNKNOWN (not readable; see the runbook fallback)")
            continue
        releases = promtext.label_values(metrics, "docstore_build_info", "release")
        started = promtext.total(metrics, "docstore_process_start_time_seconds")
        uptime = f"{(time.time() - started) / 60:.0f} min" if started else "-"
        out.append(f"{name:<8} release        {', '.join(releases) or '-'}   up {uptime}")
    out.append("```")

    out.append("")
    out.append("## API")
    if api_w is None:
        out.append("No metrics from the API.")
    else:
        out.append("| Kind | Requests | Per second | 5xx | 5xx rate | p50 | p95 | p99 |")
        out.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for kind in ("ordinary", "provider", "health"):
            def of_kind(labels: dict, k: str = kind) -> bool:
                return labels.get("kind") == k
            n = promtext.total(api_w, "docstore_api_requests_total", of_kind)
            errors = promtext.total(api_w, "docstore_api_requests_total",
                                    lambda lb, k=kind: lb.get("kind") == k and lb.get("status_class") == "5xx")
            rps = f"{n / window:.2f}" if window > 0 else "-"
            row = [kind, f"{n:.0f}", rps, f"{errors:.0f}", pct(errors, n)]
            for q in (0.5, 0.95, 0.99):
                row.append(ms(promtext.quantile(api_w, "docstore_api_request_duration_seconds", q, of_kind)))
            out.append("| " + " | ".join(row) + " |")
        in_flight = promtext.total(api_m or {}, "docstore_api_requests_in_flight")
        paused = promtext.total(api_m or {}, "docstore_writes_paused")
        out.append("")
        out.append(f"In flight now: {in_flight:.0f}. Approvals that save: {'PAUSED' if paused else 'on'}.")
        out.append("Percentiles are estimated from histogram buckets; small samples make p99 unreliable.")

    out.append("")
    out.append("## Agent")
    if agent_w is None:
        out.append("No metrics from the agent.")
    else:
        started_runs = promtext.total(agent_w, "docstore_agent_runs_started_total", lambda lb: lb.get("entrypoint") == "new")
        follow_ups = promtext.total(agent_w, "docstore_agent_runs_started_total", lambda lb: lb.get("entrypoint") == "follow_up")
        duplicates = promtext.total(agent_w, "docstore_agent_duplicate_requests_total")
        out.append(f"Tasks started: {started_runs:.0f} (plus {follow_ups:.0f} follow-up answers; "
                   f"{duplicates:.0f} retries returned an existing run and were not counted).")
        out.append("")
        out.append("| Outcome | Count | p50 | p95 |")
        out.append("| --- | --- | --- | --- |")
        finished = 0.0
        for outcome in ("completed", "awaiting_approval", "awaiting_clarification", "failed", "stopped"):
            def of_outcome(labels: dict, o: str = outcome) -> bool:
                return labels.get("outcome") == o
            n = promtext.total(agent_w, "docstore_agent_runs_terminal_total", of_outcome)
            finished += n
            out.append(f"| {outcome} | {n:.0f} | "
                       f"{ms(promtext.quantile(agent_w, 'docstore_agent_completion_seconds', 0.5, of_outcome))} | "
                       f"{ms(promtext.quantile(agent_w, 'docstore_agent_completion_seconds', 0.95, of_outcome))} |")
        failed = promtext.total(agent_w, "docstore_agent_runs_terminal_total", lambda lb: lb.get("outcome") in ("failed", "stopped"))
        out.append("")
        out.append(f"Failed or stopped: {pct(failed, finished)} of finished runs. "
                   "This is live outcome, not correctness; correctness comes from the evaluations below.")
        out.append("")
        out.append("**Workload and controls**")
        active = promtext.total(agent_m or {}, "docstore_agent_active_runs")
        limit = promtext.total(agent_m or {}, "docstore_agent_concurrency_limit")
        overloaded = promtext.total(agent_w, "docstore_agent_admission_rejected_total", lambda lb: lb.get("reason") == "overloaded")
        paused_refusals = promtext.total(agent_w, "docstore_agent_admission_rejected_total", lambda lb: lb.get("reason") == "paused")
        paused = promtext.total(agent_m or {}, "docstore_agent_paused")
        out.append(f"Active runs {active:.0f} of {limit:.0f}. No queue: requests over the limit get 429 "
                   f"({overloaded:.0f} refused). Agent: {'PAUSED' if paused else 'on'} ({paused_refusals:.0f} refused while paused).")
        out.append("")
        out.append("**Model**")
        calls = promtext.total(agent_w, "docstore_llm_calls_total")
        errors = promtext.total(agent_w, "docstore_llm_calls_total", lambda lb: lb.get("outcome") == "error")
        tokens_in = promtext.total(agent_w, "docstore_llm_tokens_total", lambda lb: lb.get("direction") == "input")
        tokens_out = promtext.total(agent_w, "docstore_llm_tokens_total", lambda lb: lb.get("direction") == "output")
        priced = promtext.total(agent_m or {}, "docstore_llm_price_configured")
        cost = promtext.total(agent_w, "docstore_llm_estimated_cost_usd_total")
        models = promtext.label_values(agent_m or {}, "docstore_llm_calls_total", "model")
        cost_text = f"${cost:.4f}" if priced else "unknown (no price configured)"
        out.append(f"Model {', '.join(models) or '-'}: {calls:.0f} calls, {errors:.0f} failed ({pct(errors, calls)}), "
                   f"p95 {ms(promtext.quantile(agent_w, 'docstore_llm_call_duration_seconds', 0.95))}. "
                   f"Tokens in/out {tokens_in:.0f}/{tokens_out:.0f}. Estimated cost {cost_text}.")
        out.append("")
        out.append("**Tools**")
        out.append("| Tool | ok | error | rejected | p95 |")
        out.append("| --- | --- | --- | --- | --- |")
        for tool in promtext.label_values(agent_w, "docstore_agent_tool_calls_total", "tool"):
            counts = [promtext.total(agent_w, "docstore_agent_tool_calls_total",
                                     lambda lb, t=tool, o=o: lb.get("tool") == t and lb.get("outcome") == o)
                      for o in ("ok", "error", "rejected")]
            p95 = promtext.quantile(agent_w, "docstore_agent_tool_call_duration_seconds", 0.95,
                                    lambda lb, t=tool: lb.get("tool") == t)
            out.append(f"| {tool} | {counts[0]:.0f} | {counts[1]:.0f} | {counts[2]:.0f} | {ms(p95)} |")

    out.append("")
    out.append("## External providers (calls made by workflows, measured in the API)")
    if api_w is None:
        out.append("No metrics from the API.")
    else:
        out.append("| Provider | Operation | ok | error | unknown | p95 |")
        out.append("| --- | --- | --- | --- | --- | --- |")
        seen = {(dict(lb).get("provider"), dict(lb).get("operation"))
                for (n, lb) in api_w if n == "docstore_provider_calls_total"}
        for provider, operation in sorted(p for p in seen if p[0]):
            counts = [promtext.total(api_w, "docstore_provider_calls_total",
                                     lambda lb, p=provider, o=operation, r=r: (lb.get("provider"), lb.get("operation"), lb.get("outcome")) == (p, o, r))
                      for r in ("ok", "error", "unknown")]
            p95 = promtext.quantile(api_w, "docstore_provider_call_duration_seconds", 0.95,
                                    lambda lb, p=provider, o=operation: (lb.get("provider"), lb.get("operation")) == (p, o))
            out.append(f"| {provider} | {operation} | {counts[0]:.0f} | {counts[1]:.0f} | {counts[2]:.0f} | {ms(p95)} |")
        if not seen:
            out.append("| - | - | - | - | - | no workflow ran in this window |")

    out.append("")
    out.append("## Runtime")
    for name, metrics in (("api", api_m), ("agent", agent_m)):
        if metrics is None:
            out.append(f"- {name}: unknown")
            continue
        rss = promtext.total(metrics, "docstore_process_resident_memory_bytes")
        cpu = promtext.total(metrics, "docstore_process_cpu_seconds")
        out.append(f"- {name}: memory {rss / 2**20:.0f} MiB, CPU {cpu:.1f} s since start (one process, measured by itself)")
    out.append("- PostgreSQL, Nginx and host disk are not in this view; see the runbook for the commands.")

    out.append("")
    out.append("## Correctness from evaluations (not live)")
    results = sorted(glob.glob(str(ROOT / "docs" / "evals" / "results" / "results-*.md")))
    if results:
        out.append(f"Latest evaluation: `{Path(results[-1]).relative_to(ROOT)}` (its own commit, model and sample size).")
    else:
        out.append("No evaluation results yet (docs/evals/README.md).")
    out.append("")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default=os.getenv("OBS_API_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--agent", default=os.getenv("OBS_AGENT_URL", "http://127.0.0.1:8001"))
    parser.add_argument("--window", type=int, default=30, help="seconds between the two readings; 0 = since start")
    parser.add_argument("--markdown", help="also write the view to this file")
    args = parser.parse_args()
    text = report(args.api.rstrip("/"), args.agent.rstrip("/"), args.window)
    print(text)
    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(text)


if __name__ == "__main__":
    main()
