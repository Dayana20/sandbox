"""End-to-end checks of the running local stack, from the host.

    python3 tests/stack/verify.py --compose "<docker compose ... arguments>" --out result.json

The stack must already be up with tests/stack/compose.verification.yaml and the data
stack. Uses only the standard library and the docker CLI. Providers and the
model are controlled; the database, API, agent, sign-in (development mode),
workflow engine, approvals, metrics and stop switches are the real code.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

API = "http://127.0.0.1:8000"
AGENT = "http://127.0.0.1:8001"
API_CONTAINER, AGENT_CONTAINER, DB_CONTAINER = (
    "document-storage-api", "document-storage-agent", "document-storage-db")
results: list[dict[str, Any]] = []


def check(area: str, name: str, ok: bool, detail: str = "") -> bool:
    results.append({"area": area, "check": name, "passed": bool(ok), "detail": detail})
    print(("ok    " if ok else "FAIL  ") + f"[{area}] {name}" + (f"  ({detail})" if detail else ""), flush=True)
    return ok


def call(method: str, url: str, user: str | None = None, body: Any = None,
         headers: dict[str, str] | None = None, timeout: float = 60) -> tuple[int, Any]:
    request = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode())
    if body is not None:
        request.add_header("Content-Type", "application/json")
    if user:
        request.add_header("Authorization", user if " " in user else f"Bearer dev:{user}")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    except (urllib.error.URLError, OSError):
        return 0, None
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw.decode("utf-8", errors="replace")


def code(body: Any) -> str:
    return body.get("error", {}).get("code", "") if isinstance(body, dict) else ""


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=False, timeout=300)
    return done.stdout + done.stderr


def wait(url: str, status: int = 200, seconds: float = 120) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if call("GET", url, timeout=15)[0] == status:
            return True
        time.sleep(1)
    return False


def sql(query: str) -> str:
    return docker("exec", DB_CONTAINER, "psql", "-XAtq", "-U", "docstore_owner", "-d", "docstore", "-c", query).strip()


def start_workflow(user: str, scenario: str, inputs: dict[str, Any]) -> tuple[int, Any]:
    return call("POST", f"{API}/v1/workflows", user,
                {"scenario": scenario, "inputs": inputs, "idempotency_key": uuid.uuid4().hex})


def decide(user: str, proposal: dict[str, Any], decision: str = "approve", digest: str | None = None) -> tuple[int, Any]:
    return call("POST", f"{API}/v1/proposals/{proposal['proposal_id']}/decision", user, {
        "decision": decision, "proposal_version": proposal["version"],
        "proposal_hash": digest or proposal["proposal_hash"]})


def agent_run(user: str, message: str, request_id: str | None = None) -> tuple[int, Any]:
    headers = {"X-Request-ID": request_id} if request_id else None
    return call("POST", f"{AGENT}/v1/agent/runs", user, {"message": message, "client_request_id": uuid.uuid4().hex},
                headers=headers)


def prepare(user: str, date: str) -> dict[str, Any]:
    status, workflow = start_workflow(user, "prepare_project_review", {"project_key": "ATLAS", "review_date": date})
    assert status == 201 and workflow["proposal_id"], (status, workflow)
    return call("GET", f"{API}/v1/proposals/{workflow['proposal_id']}", user)[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--compose", required=True, help="docker compose arguments for the application stack")
    parser.add_argument("--data-compose", required=True, help="docker compose arguments for the data stack")
    parser.add_argument("--out")
    args = parser.parse_args()
    app_compose, data_compose = shlex.split(args.compose), shlex.split(args.data_compose)

    # --- startup --------------------------------------------------------------
    area = "startup"
    check(area, "API ready (database migrated)", wait(f"{API}/health/ready"))
    check(area, "agent ready (API and its table)", wait(f"{AGENT}/health/ready"))
    check(area, "schema is at 0006", sql("SELECT version_num FROM alembic_version") == "0006")
    check(area, "database publishes no host port", docker("port", DB_CONTAINER).strip() == "")
    for name, port in ((API_CONTAINER, "8000"), (AGENT_CONTAINER, "8001")):
        check(area, f"{name} bound to loopback only", docker("port", name).strip() == f"{port}/tcp -> 127.0.0.1:{port}")
        check(area, f"{name} runs as uid 10001", docker("exec", name, "id", "-u").strip() == "10001")

    # --- authentication and authorization ---------------------------------------
    area = "auth"
    check(area, "no credential: API 401", call("GET", f"{API}/v1/whoami")[0] == 401)
    check(area, "malformed token: API 401", call("GET", f"{API}/v1/whoami", "Bearer dev:Not Valid")[0] == 401)
    check(area, "Basic header is not a user: 401", call("GET", f"{API}/v1/whoami", "Basic dXNlcjpwYXNz")[0] == 401)
    check(area, "dev:alice is alice", call("GET", f"{API}/v1/whoami", "alice")[1] == {"id": "alice"})
    check(area, "agent without credential: 401",
          call("POST", f"{AGENT}/v1/agent/runs", body={"message": "hello"})[0] == 401)
    check(area, "workflow without credential: 401", call("POST", f"{API}/v1/workflows", body={
        "scenario": "review_readiness", "inputs": {"project_key": "ATLAS"}, "idempotency_key": "x"})[0] == 401)

    # --- three verticals and approval -------------------------------------------
    area = "workflow"
    status, workflow = start_workflow("alice", "review_readiness", {"project_key": "ATLAS"})
    steps = {s["name"]: s["status"] for s in workflow.get("steps", [])} if isinstance(workflow, dict) else {}
    check(area, "S2 reads storage, issues and calendar",
          status == 201 and workflow["status"] == "completed"
          and steps == {"read_storage": "completed", "read_issues": "completed", "read_calendar": "completed"},
          f"{workflow.get('status')} {steps}")

    area = "approval"
    proposal = prepare("alice", "2026-12-04")
    path = "/projects/ATLAS/reviews/2026-12-04.md"
    download = f"{API}/files/download?path={path}"
    check(area, "S1 proposes and writes nothing before approval",
          proposal["status"] == "awaiting_approval" and call("GET", download)[0] == 404)
    status, body = decide("alice", proposal, digest="0" * 64)
    check(area, "a different hash is refused", status == 409 and call("GET", download)[0] == 404, code(body))

    area = "isolation"
    check(area, "bob cannot read alice's proposal", call("GET", f"{API}/v1/proposals/{proposal['proposal_id']}", "bob")[0] == 404)
    check(area, "bob cannot read alice's workflow", call("GET", f"{API}/v1/workflows/{proposal['workflow_id']}", "bob")[0] == 404)
    check(area, "bob cannot approve alice's proposal", decide("bob", proposal)[0] == 404 and call("GET", download)[0] == 404)

    area = "approval"
    status, outcome = decide("alice", proposal)
    check(area, "approval writes and verifies",
          status == 200 and outcome["status"] == "verified_completed" and call("GET", download)[0] == 200,
          outcome.get("status", code(outcome)) if isinstance(outcome, dict) else str(status))
    again = decide("alice", proposal)[1]
    check(area, "a repeated approval writes once",
          again.get("status") == "verified_completed"
          and sql(f"SELECT count(*) FROM approvals WHERE proposal_id = '{proposal['proposal_id']}'") == "1")

    # --- the agent ---------------------------------------------------------------
    area = "agent"
    request_id = f"smoke-{uuid.uuid4().hex[:12]}"
    status, run = agent_run("alice", "What is missing for my LTATLAS review?", request_id)
    check(area, "read-only run completes with no proposal",
          status == 201 and run["status"] == "completed" and not run.get("proposal_id"), str(run.get("status")))
    check("isolation", "bob cannot read alice's agent run",
          call("GET", f"{AGENT}/v1/agent/runs/{run.get('run_id')}", "bob")[0] == 404)
    status, preparing = agent_run("alice", "Prepare my LTATLAS review for 2026-12-05")
    check(area, "preparing run stops at the proposal",
          status == 201 and preparing["status"] == "awaiting_approval" and bool(preparing.get("proposal_id")),
          str(preparing.get("status")))
    saved = "/projects/LTATLAS/reviews/2026-12-05.md"
    check(area, "the agent wrote nothing itself", call("GET", f"{API}/files/download?path={saved}")[0] == 404)
    agent_proposal = call("GET", f"{API}/v1/proposals/{preparing['proposal_id']}", "alice")[1]
    check(area, "the user's approval saves it", decide("alice", agent_proposal)[1].get("status") == "verified_completed"
          and call("GET", f"{API}/files/download?path={saved}")[0] == 200)

    # --- observability ----------------------------------------------------------
    area = "observability"
    for base, service in ((API, "api"), (AGENT, "agent")):
        metrics = str(call("GET", f"{base}/metrics")[1])
        build = [line for line in metrics.splitlines() if line.startswith("docstore_build_info")]
        check(area, f"{service} build_info carries the release", bool(build) and "release=\"unknown\"" not in build[0],
              build[0].split("{")[-1][:60] if build else "")
    time.sleep(1)
    logs_api, logs_agent = docker("logs", API_CONTAINER), docker("logs", AGENT_CONTAINER)
    check(area, "one request id in agent events and API access lines", request_id in logs_api and request_id in logs_agent)
    check(area, "no bearer token in either log", "dev:alice" not in logs_api + logs_agent)
    status_view = docker("exec", API_CONTAINER, "python", "-m", "scripts.observability.status",
                         "--agent", "http://agent:8001", "--window", "0")
    check(area, "operations view runs inside the API container",
          "UNKNOWN" not in status_view and "agent" in status_view.lower(), status_view.strip().splitlines()[0][:80])

    # --- stop switches -----------------------------------------------------------
    area = "stop-switch"
    pending = prepare("alice", "2026-12-06")
    docker("exec", AGENT_CONTAINER, "touch", "/tmp/docstore-agent.paused")
    status, body = agent_run("alice", "What is missing for my LTATLAS review?")
    check(area, "paused agent refuses new runs", status == 503 and code(body) == "agent_paused", code(body))
    check(area, "paused agent still shows old runs",
          call("GET", f"{AGENT}/v1/agent/runs/{run['run_id']}", "alice")[0] == 200)
    docker("exec", AGENT_CONTAINER, "rm", "/tmp/docstore-agent.paused")
    check(area, "resumed agent accepts runs", agent_run("alice", "What is missing for my LTATLAS review?")[0] == 201)
    docker("exec", API_CONTAINER, "touch", "/tmp/docstore-writes.paused")
    status, body = decide("alice", pending)
    check(area, "paused writes refuse approval", status == 503 and code(body) == "writes_paused", code(body))
    check(area, "the proposal stays pending",
          call("GET", f"{API}/v1/proposals/{pending['proposal_id']}", "alice")[1]["status"] == "awaiting_approval")
    docker("exec", API_CONTAINER, "rm", "/tmp/docstore-writes.paused")

    # --- persistence across restarts ----------------------------------------------
    area = "persistence"
    before = sql("SELECT count(*) FROM workflows")
    docker("compose", *data_compose, "up", "-d", "--force-recreate", "db")
    docker("compose", *app_compose, "restart", "api", "agent")
    check(area, "stack ready again after recreating the database and restarting",
          wait(f"{API}/health/ready") and wait(f"{AGENT}/health/ready"))
    check(area, "workflows survived", sql("SELECT count(*) FROM workflows") == before, before)
    check(area, "agent run survived", call("GET", f"{AGENT}/v1/agent/runs/{run['run_id']}", "alice")[0] == 200)
    # Storage here is in memory and was reset; the pending proposal is in the database.
    check(area, "pending proposal can still be approved", decide("alice", pending)[1].get("status") == "verified_completed")

    # --- dependency failure ---------------------------------------------------------
    area = "failure"
    docker("stop", DB_CONTAINER)
    check(area, "database down: liveness stays up", call("GET", f"{API}/health")[0] == 200)
    status, body = call("GET", f"{API}/health/ready", timeout=30)
    check(area, "database down: API not ready", status == 503 and code(body) == "database_unavailable", code(body))
    status, body = start_workflow("alice", "review_readiness", {"project_key": "ATLAS"})
    check(area, "database down: workflows answer 503", status == 503, code(body))
    check(area, "database down: agent not ready", call("GET", f"{AGENT}/health/ready", timeout=30)[0] == 503)
    docker("start", DB_CONTAINER)
    check(area, "database back: ready again without restarts", wait(f"{API}/health/ready") and wait(f"{AGENT}/health/ready"))
    docker("stop", API_CONTAINER)
    check(area, "API down: agent not ready, still alive",
          call("GET", f"{AGENT}/health/ready", timeout=30)[0] == 503 and call("GET", f"{AGENT}/health")[0] == 200)
    status, body = agent_run("alice", "What is missing for my LTATLAS review?")
    check(area, "API down: a run fails clearly", status in (502, 503) or (isinstance(body, dict) and body.get("status") == "failed"),
          f"{status} {code(body) or (body or {}).get('status', '')}")
    docker("start", API_CONTAINER)
    check(area, "API back: ready", wait(f"{API}/health/ready") and wait(f"{AGENT}/health/ready"))

    failed = [r for r in results if not r["passed"]]
    summary = {"total": len(results), "failed": len(failed), "results": results}
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, indent=2)
    print(f"{len(results) - len(failed)} of {len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
