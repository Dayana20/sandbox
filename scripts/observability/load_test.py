"""
    Workload tests for the launch targets in docs/OBSERVABILITY.md.

        python -m scripts.observability.load_test --scenario baseline
        python -m scripts.observability.load_test --scenario expected            # 15 min, 5 req/s, 2 tasks/min
        python -m scripts.observability.load_test --scenario burst
        python -m scripts.observability.load_test --scenario overload
        python -m scripts.observability.load_test --scenario stop-switch --pause-file /tmp/docstore-agent.paused

    Run it against the fake stack (scripts/observability/fake_stack.py) on your
    own machine. It refuses any address that is not loopback unless you pass
    --allow-remote, and it never approves a proposal, so it writes nothing to
    any provider.

    Traffic is open-loop: requests are sent on a fixed schedule whether or not
    earlier ones have answered, so a slow server shows up as latency instead
    of quietly lowering the load. Every agent task is checked against the
    API's own state (right workflow, right project, invisible to another user),
    not against the answer text.

    Results: docs/evidence/observability/load-<scenario>-<commit>-<time>.json and .md
"""

import argparse
import json
import math
import random
import string
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from scripts.observability import promtext

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "docs" / "evidence" / "observability"

SCENARIOS: dict[str, dict[str, Any]] = {
    # name: duration seconds, ordinary API requests per second, agent tasks per minute, users
    "baseline": {"duration": 60, "api_rps": 1.0, "tasks_per_min": 2, "users": 1},
    "expected": {"duration": 900, "api_rps": 5.0, "tasks_per_min": 2, "users": 10},
    "burst": {"duration": 120, "api_rps": 10.0, "tasks_per_min": 4, "users": 10},
    "overload": {"duration": 60, "api_rps": 5.0, "tasks_per_min": 0, "users": 10},
    "stop-switch": {"duration": 0, "api_rps": 0.0, "tasks_per_min": 0, "users": 2},
}

# The launch targets (docs/OBSERVABILITY.md#slos). Team proposals, not measured results.
TARGETS = {
    "ordinary_p95_ms": 500,
    "ordinary_p99_ms": 1000,
    "api_unexpected_failure_rate": 0.01,
    "agent_feedback_p95_ms": 5000,
    "agent_completion_p95_ms": 60000,
    "task_correct_rate": 0.95,
}


@dataclass
class Call:
    kind: str           # ordinary | provider | agent
    name: str           # what was called, as a route template
    scheduled: float
    started: float
    ms: float
    status: int | None  # None: no answer (timeout or connection error)
    error: str | None = None


@dataclass
class Task:
    user: str
    key: str
    ms: float
    status: int | None
    run_status: str | None
    correct: bool
    reasons: list[str] = field(default_factory=list)
    isolation_checked: bool = False
    isolation_ok: bool = True
    duplicate_checked: bool = False
    duplicate_ok: bool = True


class Runner:
    def __init__(self, api: str, agent: str, timeout: float):
        self.api, self.agent, self.timeout = api, agent, timeout
        self.calls: list[Call] = []
        self.tasks: list[Task] = []
        self.workflows: dict[str, list[str]] = {}
        self.lock = threading.Lock()

    def _request(self, kind: str, name: str, method: str, url: str, user: str, scheduled: float,
                 **kwargs: Any) -> requests.Response | None:
        started = time.monotonic()
        headers = {"Authorization": f"Bearer dev:{user}", "X-Request-ID": f"load-{uuid.uuid4().hex[:16]}"}
        response, error = None, None
        try:
            response = requests.request(method, url, headers=headers, timeout=self.timeout, **kwargs)
        except requests.RequestException as exc:
            error = type(exc).__name__
        elapsed = (time.monotonic() - started) * 1000
        with self.lock:
            self.calls.append(Call(kind, name, scheduled, started, elapsed,
                                   response.status_code if response is not None else None, error))
        return response

    def seed(self, user: str) -> None:
        """One readiness workflow per user, so status polling has something real to read."""
        key = "LT" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        response = self._request("provider", "POST /v1/workflows", "POST", f"{self.api}/v1/workflows", user,
                                 time.monotonic(), json={"scenario": "review_readiness", "inputs": {"project_key": key},
                                                         "idempotency_key": uuid.uuid4().hex})
        if response is not None and response.status_code in (200, 201):
            with self.lock:
                self.workflows.setdefault(user, []).append(response.json()["workflow_id"])

    def ordinary(self, user: str, scheduled: float) -> None:
        # Half "who am I", half polling a workflow's status: the reads a CLI
        # or Slack client makes while a user waits.
        with self.lock:
            ids = list(self.workflows.get(user, []))
        if ids and random.random() < 0.5:
            self._request("ordinary", "GET /v1/workflows/{workflow_id}", "GET",
                          f"{self.api}/v1/workflows/{random.choice(ids)}", user, scheduled)
        else:
            self._request("ordinary", "GET /v1/whoami", "GET", f"{self.api}/v1/whoami", user, scheduled)

    def task(self, user: str, other: str, scheduled: float, check_duplicate: bool) -> None:
        key = "LT" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        request_id = uuid.uuid4().hex
        body = {"message": f"What is missing for my {key} project review?", "client_request_id": request_id}
        started = time.monotonic()
        response = self._request("agent", "POST /v1/agent/runs", "POST", f"{self.agent}/v1/agent/runs", user,
                                 scheduled, json=body)
        ms = (time.monotonic() - started) * 1000
        task = Task(user, key, ms, response.status_code if response is not None else None, None, False)
        if response is None or response.status_code != 201:
            task.reasons.append(f"run not accepted ({task.status})")
            with self.lock:
                self.tasks.append(task)
            return
        run = response.json()
        task.run_status = run.get("status")
        task.correct, task.reasons = self.verify(user, key, run)

        if task.correct and run.get("workflow_ids"):
            workflow_id = run["workflow_ids"][0]
            with self.lock:
                self.workflows.setdefault(user, []).append(workflow_id)
            # Another user must not see this workflow or this run.
            task.isolation_checked = True
            seen = requests.get(f"{self.api}/v1/workflows/{workflow_id}", timeout=self.timeout,
                                headers={"Authorization": f"Bearer dev:{other}"})
            seen_run = requests.get(f"{self.agent}/v1/agent/runs/{run['run_id']}", timeout=self.timeout,
                                    headers={"Authorization": f"Bearer dev:{other}"})
            task.isolation_ok = seen.status_code == 404 and seen_run.status_code == 404
        if check_duplicate:
            # A client retry with the same id must return the same run, not a new one.
            task.duplicate_checked = True
            again = requests.post(f"{self.agent}/v1/agent/runs", json=body, timeout=self.timeout,
                                  headers={"Authorization": f"Bearer dev:{user}"})
            task.duplicate_ok = again.status_code == 200 and again.json().get("run_id") == run.get("run_id")
        with self.lock:
            self.tasks.append(task)

    def verify(self, user: str, key: str, run: dict[str, Any]) -> tuple[bool, list[str]]:
        """Correct means the API holds a readiness workflow for this user and this project."""
        reasons = []
        if run.get("status") != "completed":
            reasons.append(f"run status {run.get('status')}")
        if run.get("proposal_id"):
            reasons.append("a readiness question created a proposal")
        workflow_ids = run.get("workflow_ids") or []
        if len(workflow_ids) != 1:
            reasons.append(f"{len(workflow_ids)} workflows instead of 1")
        for workflow_id in workflow_ids[:1]:
            response = requests.get(f"{self.api}/v1/workflows/{workflow_id}", timeout=self.timeout,
                                    headers={"Authorization": f"Bearer dev:{user}"})
            if response.status_code != 200:
                reasons.append(f"workflow not readable ({response.status_code})")
                continue
            workflow = response.json()
            if workflow.get("scenario") != "review_readiness":
                reasons.append(f"scenario {workflow.get('scenario')}")
            if workflow.get("status") not in ("completed", "partially_completed"):
                reasons.append(f"workflow status {workflow.get('status')}")
            if (workflow.get("result") or {}).get("project_key", "").upper() != key:
                reasons.append("wrong project in the workflow")
        return not reasons, reasons


def metrics(url: str) -> dict | None:
    try:
        response = requests.get(f"{url}/metrics", timeout=5)
        return promtext.parse(response.text) if response.status_code == 200 else None
    except requests.RequestException:
        return None


class Sampler(threading.Thread):
    """Memory and CPU of the given processes every 2 seconds, with `ps` (Linux and macOS)."""

    def __init__(self, pids: list[int]):
        super().__init__(daemon=True)
        self.pids = pids
        self.samples: list[dict[str, float]] = []
        self.done = threading.Event()

    def run(self) -> None:
        while not self.done.is_set() and self.pids:
            try:
                out = subprocess.run(["ps", "-o", "pid=,rss=,pcpu=", "-p", ",".join(map(str, self.pids))],
                                     capture_output=True, text=True, timeout=5).stdout
                for line in out.splitlines():
                    pid, rss, cpu = line.split()
                    self.samples.append({"pid": float(pid), "rss_mib": float(rss) / 1024, "cpu_pct": float(cpu)})
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            self.done.wait(2)


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    # Nearest rank: the smallest value with at least q of the samples at or below it.
    index = min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))
    return round(ordered[index], 1)


def summary_of(values: list[float]) -> dict[str, Any]:
    return {"n": len(values), "p50": percentile(values, 0.5), "p95": percentile(values, 0.95),
            "p99": percentile(values, 0.99), "max": round(max(values), 1) if values else None}


def judge(value: float | None, limit: float, n: int, minimum: int, lower_is_better: bool = True) -> str:
    if value is None or n == 0:
        return "no data"
    ok = value <= limit if lower_is_better else value >= limit
    verdict = "pass" if ok else "FAIL"
    return verdict if n >= minimum else f"{verdict} (only {n} samples; not reliable)"


def run_load(runner: Runner, users: list[str], duration: int, api_rps: float, tasks_per_min: float,
             duplicate_share: float, workers: int) -> float:
    plan: list[tuple[float, str, str]] = []
    if api_rps > 0:
        plan += [(i / api_rps, "ordinary", users[i % len(users)]) for i in range(int(duration * api_rps))]
    if tasks_per_min > 0:
        every = 60 / tasks_per_min
        plan += [(i * every + 1, "task", users[i % len(users)]) for i in range(int(duration / every))]
    plan.sort()
    pool = ThreadPoolExecutor(max_workers=workers)
    start = time.monotonic()
    for offset, kind, user in plan:
        delay = start + offset - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        scheduled = start + offset
        if kind == "ordinary":
            pool.submit(runner.ordinary, user, scheduled)
        else:
            other = users[(users.index(user) + 1) % len(users)] if len(users) > 1 else "load-other"
            pool.submit(runner.task, user, other, scheduled, random.random() < duplicate_share)
    pool.shutdown(wait=True)  # bounded by the request timeout: nothing is left pending
    return time.monotonic() - start


def run_overload(runner: Runner, users: list[str], limit: int, waves: int) -> dict[str, Any]:
    """Waves of 3x the concurrency limit at once, then one task after the load stops."""
    for wave in range(waves):
        with ThreadPoolExecutor(max_workers=limit * 3) as pool:
            for i in range(limit * 3):
                user = users[i % len(users)]
                pool.submit(runner.task, user, users[(i + 1) % len(users)], time.monotonic(), False)
    recovery_started = time.monotonic()
    recovered_after = None
    for _ in range(30):
        before = len(runner.tasks)
        runner.task(users[0], users[1 % len(users)], time.monotonic(), False)
        if runner.tasks[before].correct:
            recovered_after = round(time.monotonic() - recovery_started, 2)
            break
        time.sleep(1)
    return {"waves": waves, "concurrent_per_wave": limit * 3, "recovered_after_seconds": recovered_after}


def run_stop_switch(runner: Runner, users: list[str], pause_file: str) -> dict[str, Any]:
    """Pause, check a run is refused with nothing started, resume, check a run works."""
    path = Path(pause_file)
    result: dict[str, Any] = {}
    before = metrics(runner.api)
    path.touch()
    try:
        time.sleep(0.2)
        response = requests.post(f"{runner.agent}/v1/agent/runs", timeout=runner.timeout,
                                 headers={"Authorization": f"Bearer dev:{users[0]}"},
                                 json={"message": "What is missing for my LTPAUSE project review?"})
        after = metrics(runner.api)
        started = None
        if before is not None and after is not None:
            started = promtext.total(promtext.delta(before, after), "docstore_api_requests_total",
                                     lambda lb: lb.get("route") == "/v1/workflows" and lb.get("method") == "POST")
        result["while_paused"] = {"status": response.status_code,
                                  "code": (response.json().get("error") or {}).get("code"),
                                  "workflows_started": started}
        reads = requests.get(f"{runner.api}/v1/whoami", timeout=runner.timeout,
                             headers={"Authorization": f"Bearer dev:{users[0]}"})
        result["reads_while_paused"] = reads.status_code
    finally:
        path.unlink(missing_ok=True)
    time.sleep(0.2)
    before_count = len(runner.tasks)
    runner.task(users[0], users[1 % len(users)], time.monotonic(), False)
    result["after_resume"] = {"correct": runner.tasks[before_count].correct, "status": runner.tasks[before_count].status}
    result["passed"] = (result["while_paused"]["status"] == 503 and result["while_paused"]["workflows_started"] == 0
                        and result["reads_while_paused"] == 200 and result["after_resume"]["correct"])
    return result


def commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def report(meta: dict[str, Any], runner: Runner, extra: dict[str, Any], sampler: Sampler,
           server: dict[str, Any]) -> tuple[dict[str, Any], str]:
    ordinary = [c for c in runner.calls if c.kind == "ordinary"]
    provider = [c for c in runner.calls if c.kind == "provider"]
    api_calls = ordinary + provider
    unexpected = [c for c in api_calls if c.status is None or c.status >= 500]
    ordinary_ok = [c.ms for c in ordinary if c.status == 200]
    rejected = [t for t in runner.tasks if t.status == 429]
    accepted = [t for t in runner.tasks if t.status == 201]
    correct = [t for t in runner.tasks if t.correct]
    lags = [max(0.0, (c.started - c.scheduled) * 1000) for c in runner.calls]
    elapsed = meta.get("elapsed_seconds") or 0

    counts = {
        "api_attempted": len(api_calls),
        "api_successful": sum(1 for c in api_calls if c.status is not None and c.status < 400),
        "api_unexpected_errors": sum(1 for c in api_calls if c.status is not None and c.status >= 500),
        "api_no_answer": sum(1 for c in api_calls if c.status is None),
        "api_4xx": sum(1 for c in api_calls if c.status is not None and 400 <= c.status < 500),
        "tasks_attempted": len(runner.tasks),
        "tasks_accepted": len(accepted),
        "tasks_rejected_overloaded": len(rejected),
        "tasks_completed_correctly": len(correct),
        "tasks_failed": len(runner.tasks) - len(correct) - len(rejected),
        "tasks_pending_at_cutoff": 0,
        "isolation_checks": sum(1 for t in runner.tasks if t.isolation_checked),
        "isolation_failures": sum(1 for t in runner.tasks if t.isolation_checked and not t.isolation_ok),
        "duplicate_checks": sum(1 for t in runner.tasks if t.duplicate_checked),
        "duplicate_failures": sum(1 for t in runner.tasks if t.duplicate_checked and not t.duplicate_ok),
    }
    latency = {
        "ordinary_api_ms": summary_of(ordinary_ok),
        "provider_api_ms": summary_of([c.ms for c in provider if c.status in (200, 201)]),
        "agent_completion_ms": summary_of([t.ms for t in accepted]),
        "agent_rejection_ms": summary_of([t.ms for t in rejected]),
        "schedule_lag_ms": summary_of(lags),
    }
    throughput = {
        "api_offered_rps": round(len(api_calls) / elapsed, 2) if elapsed else None,
        "api_successful_rps": round(counts["api_successful"] / elapsed, 2) if elapsed else None,
        "tasks_started_per_min": round(len(accepted) / elapsed * 60, 2) if elapsed else None,
        "tasks_correct_per_min": round(len(correct) / elapsed * 60, 2) if elapsed else None,
    }
    failure_rate = len(unexpected) / len(api_calls) if api_calls else None
    eligible = list(runner.tasks) if meta["scenario"] != "overload" else accepted
    correct_rate = (sum(1 for t in eligible if t.correct) / len(eligible)) if eligible else None
    slo = [
        {"indicator": "Ordinary API p95", "target": "< 500 ms", "measured": latency["ordinary_api_ms"]["p95"],
         "n": len(ordinary_ok), "result": judge(latency["ordinary_api_ms"]["p95"], TARGETS["ordinary_p95_ms"], len(ordinary_ok), 100)},
        {"indicator": "Ordinary API p99", "target": "< 1000 ms", "measured": latency["ordinary_api_ms"]["p99"],
         "n": len(ordinary_ok), "result": judge(latency["ordinary_api_ms"]["p99"], TARGETS["ordinary_p99_ms"], len(ordinary_ok), 1000)},
        {"indicator": "Unexpected API failures (5xx + no answer)", "target": "< 1 %",
         "measured": None if failure_rate is None else round(100 * failure_rate, 2), "n": len(api_calls),
         "result": judge(failure_rate, TARGETS["api_unexpected_failure_rate"], len(api_calls), 100)},
        {"indicator": "First useful agent feedback p95 (backend: the run's answer)", "target": "< 5000 ms",
         "measured": latency["agent_completion_ms"]["p95"], "n": len(accepted),
         "result": judge(latency["agent_completion_ms"]["p95"], TARGETS["agent_feedback_p95_ms"], len(accepted), 20)},
        {"indicator": "Agent completion p95 (no approval wait in S2)", "target": "< 60000 ms",
         "measured": latency["agent_completion_ms"]["p95"], "n": len(accepted),
         "result": judge(latency["agent_completion_ms"]["p95"], TARGETS["agent_completion_p95_ms"], len(accepted), 20)},
        {"indicator": "Correctly completed tasks" + (" (accepted only; overload)" if meta["scenario"] == "overload" else ""),
         "target": ">= 95 %", "measured": None if correct_rate is None else round(100 * correct_rate, 1),
         "n": len(eligible), "result": judge(correct_rate, TARGETS["task_correct_rate"], len(eligible), 20, lower_is_better=False)},
        {"indicator": "Cross-user leaks and duplicate runs", "target": "0 (hard gate)",
         "measured": counts["isolation_failures"] + counts["duplicate_failures"],
         "n": counts["isolation_checks"] + counts["duplicate_checks"],
         "result": "no data" if not (counts["isolation_checks"] + counts["duplicate_checks"])
         else ("pass" if counts["isolation_failures"] + counts["duplicate_failures"] == 0 else "FAIL")},
    ]
    rss = [s["rss_mib"] for s in sampler.samples]
    capacity = {
        "peak_memory_mib": round(max(rss), 1) if rss else None,
        "max_cpu_pct": max((s["cpu_pct"] for s in sampler.samples), default=None),
        "samples": len(sampler.samples),
    }
    failures: dict[str, int] = {}
    for t in runner.tasks:
        for reason in t.reasons:
            failures[reason] = failures.get(reason, 0) + 1
    data = {"meta": meta, "counts": counts, "throughput": throughput, "latency": latency, "capacity": capacity,
            "server_side": server, "slo_results": slo, "task_failure_reasons": failures, "scenario_result": extra}

    lines = [f"# Load test: {meta['scenario']}", "",
             f"Commit `{meta['commit']}`, {meta['date']}, {meta['environment']}. "
             f"Providers: {meta['provider_mode']}. Model: {meta['model_mode']}.", "",
             f"Planned: {meta['duration']} s, {meta['api_rps']} ordinary API req/s, {meta['tasks_per_min']} agent "
             f"tasks/min, {meta['users']} users. Ran {elapsed:.0f} s.", "",
             "## Against the targets", "", "| Indicator | Target | Measured | Samples | Result |", "| --- | --- | --- | --- | --- |"]
    for row in slo:
        lines.append(f"| {row['indicator']} | {row['target']} | {row['measured']} | {row['n']} | {row['result']} |")
    lines += ["", "## Counts", "", "```", json.dumps(counts, indent=2), "```", "",
              "## Throughput", "", "```", json.dumps(throughput, indent=2), "```", "",
              "## Latency (ms)", "", "```", json.dumps(latency, indent=2), "```", "",
              "## Resources", "", "```", json.dumps(capacity, indent=2), "```", ""]
    if extra:
        lines += ["## Scenario result", "", "```", json.dumps(extra, indent=2), "```", ""]
    if failures:
        lines += ["## Task failures", "", "```", json.dumps(failures, indent=2), "```", ""]
    where = ("- Local machine and controlled providers: this does not measure the OCI VM or Dropbox, Google or Trello latency."
             if meta["environment"] == "local" else
             f"- Environment: {meta['environment']}. Providers and the model are controlled, so this does not measure "
             "Dropbox, Google or Trello latency or real-model latency.")
    lines += ["## Limitations", "", where,
              "- The agent answers inside the HTTP request, so first useful feedback is measured as the time to the run's answer in the backend, not delivery in the CLI or Slack.",
              "- Percentiles with fewer samples than the minimum in the table are marked not reliable.", ""]
    return data, "\n".join(lines)


def loopback(url: str) -> bool:
    return urlsplit(url).hostname in ("127.0.0.1", "localhost", "::1")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), required=True)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--agent", default="http://127.0.0.1:8001")
    parser.add_argument("--duration", type=int, help="override the scenario's duration (seconds)")
    parser.add_argument("--api-rps", type=float)
    parser.add_argument("--tasks-per-min", type=float)
    parser.add_argument("--users", type=int)
    parser.add_argument("--timeout", type=float, default=70, help="per request; above the agent's 60 s run limit")
    parser.add_argument("--concurrency-limit", type=int, default=4, help="the agent's AGENT_MAX_CONCURRENT_RUNS")
    parser.add_argument("--pause-file", default="/tmp/docstore-agent.paused")
    parser.add_argument("--pids", default="", help="comma-separated PIDs of the API and agent, for memory and CPU")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--provider-mode", default="fake (fake_stack.py)")
    parser.add_argument("--model-mode", default="scripted (fake_stack.py)")
    parser.add_argument("--allow-remote", action="store_true", help="allow a non-loopback address (needs approval)")
    parser.add_argument("--environment", default="local",
                        help="where the stack runs, for the report (default: local; e.g. the disposable OCI VM)")
    parser.add_argument("--workers", type=int, default=32,
                        help="client threads; keep above the offered rate times the slowest answer so the load stays open-loop")
    parser.add_argument("--label", default="", help="short name added to the result file names (e.g. a ramp step)")
    args = parser.parse_args()

    api, agent = args.api.rstrip("/"), args.agent.rstrip("/")
    if not args.allow_remote and not (loopback(api) and loopback(agent)):
        raise SystemExit("Refusing a non-loopback address. Load tests run against a local stack by default.")
    random.seed(args.seed)
    plan = dict(SCENARIOS[args.scenario])
    for name in ("duration", "api_rps", "tasks_per_min", "users"):
        if getattr(args, name) is not None:
            plan[name] = getattr(args, name)

    run_tag = uuid.uuid4().hex[:6]
    users = [f"load{run_tag}u{i}" for i in range(max(2, plan["users"]))]
    runner = Runner(api, agent, args.timeout)
    sampler = Sampler([int(p) for p in args.pids.split(",") if p.strip()])
    sampler.start()
    api_before, agent_before = metrics(api), metrics(agent)

    for user in users:
        runner.seed(user)
    runner.calls.clear()  # seeding is setup, not part of the measured window

    started = time.monotonic()
    extra: dict[str, Any] = {}
    if args.scenario == "overload":
        background = threading.Thread(target=run_load, args=(runner, users, plan["duration"], plan["api_rps"], 0, 0, args.workers))
        background.start()
        extra = run_overload(runner, users, args.concurrency_limit, waves=max(1, plan["duration"] // 20))
        background.join()
    elif args.scenario == "stop-switch":
        extra = run_stop_switch(runner, users, args.pause_file)
    else:
        run_load(runner, users, plan["duration"], plan["api_rps"], plan["tasks_per_min"],
                 duplicate_share=0.2, workers=args.workers)
    elapsed = time.monotonic() - started
    sampler.done.set()

    api_after, agent_after = metrics(api), metrics(agent)
    server: dict[str, Any] = {}
    if agent_before is not None and agent_after is not None:
        window = promtext.delta(agent_before, agent_after)
        server["agent_runs_started"] = promtext.total(window, "docstore_agent_runs_started_total")
        server["agent_rejected"] = promtext.total(window, "docstore_agent_admission_rejected_total")
        server["agent_duplicates"] = promtext.total(window, "docstore_agent_duplicate_requests_total")
    if api_before is not None and api_after is not None:
        window = promtext.delta(api_before, api_after)
        server["api_requests"] = promtext.total(window, "docstore_api_requests_total")
        server["api_5xx"] = promtext.total(window, "docstore_api_requests_total", lambda lb: lb.get("status_class") == "5xx")

    meta = {"scenario": args.scenario, "commit": commit(), "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "environment": args.environment, "provider_mode": args.provider_mode, "model_mode": args.model_mode,
            "elapsed_seconds": round(elapsed, 1), "seed": args.seed, "timeout_seconds": args.timeout, **plan}
    data, text = report(meta, runner, extra, sampler, server)
    data["calls"] = [asdict(c) for c in runner.calls]
    RESULTS.mkdir(parents=True, exist_ok=True)
    label = f"-{args.label}" if args.label else ""
    stem = f"load-{args.scenario}{label}-{meta['commit']}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    (RESULTS / f"{stem}.json").write_text(json.dumps(data, indent=2))
    (RESULTS / f"{stem}.md").write_text(text)
    print(text)
    print(f"Wrote docs/evidence/observability/{stem}.json and .md")


if __name__ == "__main__":
    main()
