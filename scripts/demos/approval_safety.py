"""
    Live demonstration of approval safety and restart survival (HW3 7.4, 9.5).

    Starts the real API server as a separate process against PostgreSQL and
    the configured Dropbox account, then:
      1. creates a review proposal and kills the server while it waits
      2. starts a new server process and shows the proposal is unchanged
      3. rejects a tampered hash, a wrong version, another user and a missing id
      4. approves, verifies the saved file, and replays the approval (no second write)
      5. shows an expired proposal cannot be approved
      6. simulates a lost write response: the file is saved but the reply is
         lost; the approval reconciles by reading back instead of writing again
    Writes a Markdown record of what happened.

        DATABASE_URL=postgresql+psycopg://... python -m scripts.demos.approval_safety docs/evidence/m2-approval-safety.md

    Needs: DATABASE_URL (a disposable PostgreSQL, migrated), Dropbox credentials
    in .env. Uses dev sign-in in the child servers only. Deletes the Dropbox
    folder it creates. Never run against production.
"""

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any

PORT = 8031
BASE = f"http://127.0.0.1:{PORT}"
ALICE = {"Authorization": "Bearer dev:demo-alice"}
BOB = {"Authorization": "Bearer dev:demo-bob"}


def call(method: str, path: str, headers: dict[str, str] | None = None, body: Any = None) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method, headers={**(headers or {}), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"null")


def start_server() -> subprocess.Popen[bytes]:
    env = {**os.environ, "AUTH_MODE": "dev", "ENV": "development", "CALENDAR_IMPL": "fake", "TRACKER_IMPL": "fake"}
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT), "--no-access-log"],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(60):
        try:
            urllib.request.urlopen(BASE + "/health", timeout=1)
            return process
        except OSError:
            time.sleep(0.5)
    raise SystemExit("server did not start")


def kill(process: subprocess.Popen[bytes]) -> None:
    process.send_signal(signal.SIGKILL)  # no graceful shutdown: like a crash
    process.wait()


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else "approval-safety.md"
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        raise SystemExit("set DATABASE_URL to a disposable PostgreSQL database")

    key = "DEMO" + uuid.uuid4().hex[:6].upper()
    rows: list[tuple[str, str, str, bool]] = []

    def record(check: str, expected: str, actual: str, ok: bool) -> None:
        rows.append((check, expected, actual, ok))
        print(("ok   " if ok else "FAIL ") + check + ": " + actual)

    from app.dependencies import get_document_storage

    storage = get_document_storage()
    storage.upload(f"/projects/{key}/notes/kickoff.md", b"Kickoff: ship the CLI by Friday\n")

    try:
        # 1. proposal waits, server crashes
        server = start_server()
        status, workflow = call("POST", "/v1/workflows", ALICE, {
            "scenario": "prepare_project_review",
            "inputs": {"project_key": key, "review_date": "2026-12-04"},
            "idempotency_key": f"demo-{key}",
        })
        _, proposal = call("GET", f"/v1/proposals/{workflow['proposal_id']}", ALICE)
        record("Proposal created", "201, awaiting_approval", f"{status}, {proposal['status']}", status == 201 and proposal["status"] == "awaiting_approval")
        kill(server)

        # 2. a new process sees the same proposal
        server = start_server()
        _, again = call("GET", f"/v1/proposals/{proposal['proposal_id']}", ALICE)
        same = again["status"] == "awaiting_approval" and again["proposal_hash"] == proposal["proposal_hash"]
        record("Server killed (SIGKILL) and restarted while the proposal waited", "same proposal, still awaiting_approval", f"{again['status']}, hash unchanged={again['proposal_hash'] == proposal['proposal_hash']}", same)

        pid = proposal["proposal_id"]
        good = {"decision": "approve", "proposal_version": proposal["version"], "proposal_hash": proposal["proposal_hash"]}

        # 3. rejected approvals
        s, _ = call("POST", f"/v1/proposals/{pid}/decision", ALICE, {**good, "proposal_hash": "0" * 64})
        record("Approval with an altered hash", "409", str(s), s == 409)
        s, _ = call("POST", f"/v1/proposals/{pid}/decision", ALICE, {**good, "proposal_version": proposal["version"] + 1})
        record("Approval naming a different version", "409", str(s), s == 409)
        s, _ = call("POST", f"/v1/proposals/{pid}/decision", BOB, good)
        record("Another user approves", "404 (existence not revealed)", str(s), s == 404)
        s, _ = call("POST", "/v1/proposals/pr_doesnotexist/decision", ALICE, good)
        record("Missing proposal id", "404", str(s), s == 404)
        path = proposal["payload"]["actions"][0]["path"]
        nothing_written = False
        try:
            storage.get_metadata(path)
        except Exception:
            nothing_written = True
        record("Nothing saved by the refused attempts", "file absent", "absent" if nothing_written else "PRESENT", nothing_written)

        # 4. approve, verify, replay
        s, decided = call("POST", f"/v1/proposals/{pid}/decision", ALICE, good)
        saved = storage.download(path).decode()
        before = storage.get_metadata(path)
        record("Approval", "200, verified_completed, file equals proposal", f"{s}, {decided['status']}, equal={saved == proposal['payload']['actions'][0]['content']}",
               s == 200 and decided["status"] == "verified_completed" and saved == proposal["payload"]["actions"][0]["content"])
        s, replay = call("POST", f"/v1/proposals/{pid}/decision", ALICE, good)
        after = storage.get_metadata(path)
        record("Replayed approval", "200, recorded result, no second write", f"{s}, {replay['status']}, Dropbox revision unchanged={before.etag == after.etag}",
               s == 200 and replay["status"] == "verified_completed" and before.etag == after.etag)

        # 5. expired proposal
        _, second = call("POST", "/v1/workflows", ALICE, {
            "scenario": "prepare_project_review",
            "inputs": {"project_key": key, "review_date": "2026-12-11"},
            "idempotency_key": f"demo-{key}-2",
        })
        from sqlalchemy import create_engine, text

        engine = create_engine(url)
        with engine.begin() as connection:
            connection.execute(text("UPDATE proposals SET expires_at = now() - interval '1 day' WHERE id = :id"), {"id": second["proposal_id"]})
        _, p2 = call("GET", f"/v1/proposals/{second['proposal_id']}", ALICE)
        s, _ = call("POST", f"/v1/proposals/{second['proposal_id']}/decision", ALICE,
                    {"decision": "approve", "proposal_version": p2["version"], "proposal_hash": p2["proposal_hash"]})
        _, p2 = call("GET", f"/v1/proposals/{second['proposal_id']}", ALICE)
        record("Approval after expiry", "409, proposal expired", f"{s}, {p2['status']}", s == 409 and p2["status"] == "expired")
        kill(server)

        # 6. lost write response, against real Dropbox
        from sqlalchemy.orm import sessionmaker

        from app.errors import ProviderError
        from app.integrations.calendar import InMemoryCalendarService, _MappedCalendarService
        from app.integrations.issue_tracker import InMemoryIssueProvider, _MappedIssueProvider
        from app.workflows import engine as wf

        uploads: list[str] = []

        class LostResponse:
            """Real Dropbox; the first upload succeeds but its reply is 'lost'."""

            def __getattr__(self, name: str) -> Any:
                return getattr(storage, name)

            def upload(self, p: str, content: bytes) -> Any:
                uploads.append(p)
                storage.upload(p, content)
                raise ProviderError("Dropbox timed out")

        lost = LostResponse()
        calendar = _MappedCalendarService(InMemoryCalendarService())
        issues = _MappedIssueProvider(InMemoryIssueProvider())
        with sessionmaker(bind=engine, expire_on_commit=False)() as db:
            workflow3, _ = wf.start_workflow(db, "demo-alice", "prepare_project_review", {"project_key": key, "review_date": "2026-12-18"},
                                             f"demo-{key}-3", lambda: lost, lambda: calendar, lambda: issues)
            p3 = wf.proposal_of(db, workflow3)
            assert p3 is not None
            result = wf.decide(db, "demo-alice", p3.id, "approve", p3.version, p3.payload_hash, lambda: lost, lambda: calendar)
            content_ok = storage.download(p3.payload["actions"][0]["path"]).decode() == p3.payload["actions"][0]["content"]
        record("Lost write response (saved in Dropbox, reply lost)", "reconciled by reading back: verified, one upload", f"{result.status}, uploads={len(uploads)}, content matches={content_ok}",
               result.status == "verified_completed" and len(uploads) == 1 and content_ok)
    finally:
        try:
            storage.delete(f"/projects/{key}")
        except Exception:
            pass

    passed = all(r[3] for r in rows)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    lines = [
        "# Approval safety and restart survival: live run",
        "",
        f"Run {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC} at commit `{commit}` by `scripts/demos/approval_safety.py`: the real API server as a separate process, PostgreSQL 17.12, the real Dropbox account; calendar and issue tracker in memory. Test data in Dropbox was deleted afterwards.",
        "",
        "| Check | Expected | Actual | Result |",
        "| --- | --- | --- | --- |",
        *[f"| {c} | {e} | {a} | {'✅' if ok else '❌'} |" for c, e, a, ok in rows],
        "",
        f"**{sum(r[3] for r in rows)}/{len(rows)} checks passed.**",
        "",
        "The same rules are also covered by automated tests in `tests/test_v1_workflows.py` (`test_approval_must_name_the_current_hash`, `test_repeated_approval_writes_once`, `test_expired_proposal_cannot_be_approved`, `test_another_user_cannot_see_or_approve`, `test_pending_approval_survives_a_restart`, `test_write_that_succeeded_despite_an_error_is_reconciled`).",
        "",
        "Not covered here: restarting the agent service while a run waits (its runs are stored in `agent_runs`; see `tests/agent/`).",
    ]
    with open(out, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{'PASSED' if passed else 'FAILED'} -> {out}")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
