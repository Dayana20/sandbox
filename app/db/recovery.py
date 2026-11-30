"""
    Database recovery checks (Phase 3): seed synthetic data, record what a
    database holds, and verify a restored copy against that record.

        python -m app.db.recovery seed       # synthetic two-user data (empty DB only)
        python -m app.db.recovery snapshot   # print the expected state as JSON
        python -m app.db.recovery verify --expect expected.json

    Uses DATABASE_URL. Verification reads rows directly and also goes through
    the real API (with controlled providers) to prove that isolation and
    approval replay protection still hold after a restore. Prints no row
    content beyond ids and statuses.
"""

import argparse
import json
import logging
import os
import sys
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db.models import AgentRun, Approval, AuditEvent, Proposal, TrackedEvent, User, Workflow, WorkflowStep
from app.db.session import get_sessionmaker
from app.errors import FileConflictError, FileNotFoundError
from app.models.file import FileResource

SYNTHETIC_USERS = ("recovery-alice", "recovery-bob")
TABLES = (User, Workflow, WorkflowStep, Proposal, Approval, TrackedEvent, AuditEvent, AgentRun)


# --- seed ---------------------------------------------------------------------------


class _MemoryStorage:
    """Just enough storage for the review workflow, kept in memory."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def upload(self, path: str, content: bytes) -> FileResource:
        if path in self.files:
            raise FileConflictError(f"File already exists: {path}")
        self.files[path] = content
        return self.get_metadata(path)

    def get_metadata(self, path: str) -> FileResource:
        if path not in self.files:
            raise FileNotFoundError(f"File not found: {path}")
        return FileResource(id=path, name=path.rsplit("/", 1)[-1], path=path, size=len(self.files[path]), type="file")

    def download(self, path: str) -> bytes:
        self.get_metadata(path)
        return self.files[path]

    def list_files(self, path: str) -> list[FileResource]:
        children = [p for p in self.files if p.rsplit("/", 1)[0] == path]
        if not children:
            raise FileNotFoundError(f"Folder not found: {path}")
        return [self.get_metadata(p) for p in sorted(children)]


class _Providers:
    """Controlled storage, calendar and issues: nothing leaves the process."""

    def __init__(self) -> None:
        from app.integrations.calendar import InMemoryCalendarService, _MappedCalendarService
        from app.integrations.issue_tracker import InMemoryIssueProvider, _MappedIssueProvider

        self.storage = _MemoryStorage()
        self.calendar = _MappedCalendarService(InMemoryCalendarService())
        issues = InMemoryIssueProvider()
        issues.create_issue("[ATLAS] Fix login")
        self.issues = _MappedIssueProvider(issues)


def seed(db: Session) -> dict[str, Any]:
    """
        Two users with workflows in every interesting state: completed (with a
        consumed approval and a tracked meeting), pending approval, rejected,
        expired. Refuses unless the database is empty and seeding is allowed.
    """
    if os.getenv("DOCSTORE_ALLOW_SYNTHETIC_SEED") != "1":
        raise SystemExit("refused: set DOCSTORE_ALLOW_SYNTHETIC_SEED=1 (disposable databases only)")
    if db.scalar(select(func.count()).select_from(User)):
        raise SystemExit("refused: the database already has users")

    from app.workflows import engine

    p = _Providers()
    storage: Callable[[], Any] = lambda: p.storage  # noqa: E731
    calendar: Callable[[], Any] = lambda: p.calendar  # noqa: E731
    issues: Callable[[], Any] = lambda: p.issues  # noqa: E731
    review = {"project_key": "atlas", "review_date": "2026-12-04"}
    meeting = {"start": "2026-12-04T15:00:00-05:00", "end": "2026-12-04T15:30:00-05:00"}

    def run(user: str, key: str, inputs: dict[str, Any]) -> Proposal:
        workflow, _ = engine.start_workflow(db, user, "prepare_project_review", inputs, key, storage, calendar, issues)
        proposal = engine.proposal_of(db, workflow)
        assert proposal is not None
        return proposal

    alice, bob = SYNTHETIC_USERS
    done = run(alice, "seed-completed", {**review, "schedule_meeting": meeting})
    engine.decide(db, alice, done.id, "approve", done.version, done.payload_hash, storage, calendar)
    run(alice, "seed-pending", {**review, "review_date": "2026-12-11"})
    expired = run(alice, "seed-expired", {**review, "review_date": "2026-12-18"})
    expired.status = "expired"
    rejected = run(bob, "seed-rejected", {"project_key": "zeus", "review_date": "2026-12-04"})
    engine.decide(db, bob, rejected.id, "reject", rejected.version, rejected.payload_hash, storage, calendar)
    run(bob, "seed-pending", {"project_key": "zeus", "review_date": "2026-12-11"})
    engine.start_workflow(db, bob, "review_readiness", {"project_key": "zeus"}, "seed-readiness", storage, calendar, issues)
    # An agent conversation waiting on the approval above (synthetic text only).
    db.add(AgentRun(
        id="run_recovery_alice", user_id=alice, status="awaiting_approval", stop_reason="awaiting_approval",
        messages=[{"role": "user", "content": "Prepare my review (synthetic)"}], trace=[],
        proposal_id=done.id, workflow_ids=[], tool_calls=2, model="fake", prompt_version="v1",
        tool_version="v1", input_tokens=10, output_tokens=5,
    ))
    db.commit()
    return snapshot(db)


def write_marker(db: Session) -> str:
    """One more workflow, written after a backup, to make the loss window visible."""
    if os.getenv("DOCSTORE_ALLOW_SYNTHETIC_SEED") != "1":
        raise SystemExit("refused: set DOCSTORE_ALLOW_SYNTHETIC_SEED=1 (disposable databases only)")
    from app.workflows import engine

    p = _Providers()
    storage: Callable[[], Any] = lambda: p.storage  # noqa: E731
    calendar: Callable[[], Any] = lambda: p.calendar  # noqa: E731
    issues: Callable[[], Any] = lambda: p.issues  # noqa: E731
    workflow, _ = engine.start_workflow(
        db, SYNTHETIC_USERS[0], "review_readiness", {"project_key": "atlas"}, "written-after-backup",
        storage, calendar, issues,
    )
    return workflow.id


# --- snapshot -----------------------------------------------------------------------


def snapshot(db: Session) -> dict[str, Any]:
    """Exact ids and statuses per user, plus row counts. No content."""
    users: dict[str, Any] = {}
    for user_id in db.scalars(select(User.id).order_by(User.id)):
        workflows = db.scalars(select(Workflow).where(Workflow.user_id == user_id).order_by(Workflow.id)).all()
        proposals = db.scalars(select(Proposal).where(Proposal.user_id == user_id).order_by(Proposal.id)).all()
        users[user_id] = {
            "workflows": {w.id: {"status": w.status, "idempotency_key": w.idempotency_key, "request_digest": w.request_digest} for w in workflows},
            "proposals": {p.id: {"status": p.status, "payload_hash": p.payload_hash, "version": p.version} for p in proposals},
            "approvals": sorted(db.scalars(select(Approval.proposal_id).where(Approval.user_id == user_id))),
            "tracked_events": sorted(db.scalars(select(TrackedEvent.event_id).where(TrackedEvent.user_id == user_id))),
            "agent_runs": {r.id: {"status": r.status, "proposal_id": r.proposal_id} for r in db.scalars(
                select(AgentRun).where(AgentRun.user_id == user_id).order_by(AgentRun.id))},
        }
    return {
        "schema_revision": db.scalar(text("SELECT version_num FROM alembic_version")),
        "row_counts": {t.__tablename__: db.scalar(select(func.count()).select_from(t)) for t in TABLES},
        "users": users,
    }


# --- verify -------------------------------------------------------------------------


def verify(db: Session, expected: dict[str, Any]) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    actual = snapshot(db)

    checks["schema_matches"] = actual["schema_revision"] == expected["schema_revision"]
    checks["row_counts_match"] = actual["row_counts"] == expected["row_counts"]
    checks["expected_user_data_matches"] = actual["users"] == expected["users"]

    # Referential integrity: no orphaned rows (the foreign keys should make
    # these impossible; checked anyway because a restore can disable them).
    orphans = db.scalar(text(
        "SELECT (SELECT count(*) FROM workflow_steps s LEFT JOIN workflows w ON w.id = s.workflow_id WHERE w.id IS NULL)"
        " + (SELECT count(*) FROM proposals p LEFT JOIN users u ON u.id = p.user_id WHERE u.id IS NULL)"
        " + (SELECT count(*) FROM approvals a LEFT JOIN proposals p ON p.id = a.proposal_id WHERE p.id IS NULL)"
    ))
    checks["no_orphaned_rows"] = orphans == 0
    duplicate_approvals = db.scalar(text(
        "SELECT count(*) FROM (SELECT proposal_id FROM approvals GROUP BY proposal_id HAVING count(*) > 1) d"
    ))
    checks["one_approval_per_proposal"] = duplicate_approvals == 0
    checks.update(_api_checks(db, actual))
    checks["passed"] = all(v for k, v in checks.items() if isinstance(v, bool))
    return checks


def _api_checks(db: Session, state: dict[str, Any]) -> dict[str, Any]:
    """Isolation and replay protection, through the real HTTP API."""
    from fastapi.testclient import TestClient

    from app.api.routes import v1_workflows
    from app.core.config import settings
    from app.db.session import get_db
    from app.main import app

    # Request logs from these checks would bury the result. Set after the
    # import, because app.main configures these loggers when it loads.
    for name in ("app.access", "app.requests"):
        logging.getLogger(name).setLevel(logging.ERROR)

    providers = _Providers()
    writes: list[str] = []
    original = providers.storage.upload

    def counting_upload(path: str, content: bytes) -> Any:
        writes.append(path)
        return original(path, content)

    providers.storage.upload = counting_upload  # type: ignore[method-assign]

    def session() -> Any:
        yield db

    settings.auth_mode = "dev"  # this process only; never the running service
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[v1_workflows.storage_factory] = lambda: (lambda: providers.storage)
    app.dependency_overrides[v1_workflows.calendar_factory] = lambda: (lambda: providers.calendar)
    client = TestClient(app)
    as_user = {u: {"Authorization": f"Bearer dev:{u}"} for u in state["users"]}
    results: dict[str, Any] = {}

    try:
        owners = list(state["users"].items())
        isolated = True
        for owner, data in owners:
            others = [u for u in state["users"] if u != owner]
            for proposal_id in data["proposals"]:
                if client.get(f"/v1/proposals/{proposal_id}", headers=as_user[owner]).status_code != 200:
                    isolated = False
                for other in others:
                    if client.get(f"/v1/proposals/{proposal_id}", headers=as_user[other]).status_code != 404:
                        isolated = False
        results["user_isolation"] = isolated

        # A consumed approval returns its recorded result and writes nothing;
        # a stale (rejected/expired) proposal cannot be approved.
        replay_safe = True
        for owner, data in owners:
            for proposal_id, proposal in data["proposals"].items():
                if proposal["status"] == "awaiting_approval":
                    continue
                body = {"decision": "approve", "proposal_version": proposal["version"], "proposal_hash": proposal["payload_hash"]}
                response = client.post(f"/v1/proposals/{proposal_id}/decision", headers=as_user[owner], json=body)
                if proposal_id in data["approvals"] and proposal["status"] not in ("rejected",):
                    replay_safe &= response.status_code == 200 and response.json()["status"] == proposal["status"]
                else:
                    replay_safe &= response.status_code == 409
        results["approval_replay_protection"] = replay_safe and not writes
        results["writes_during_verification"] = len(writes)
    finally:
        app.dependency_overrides.clear()
        db.rollback()
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["seed", "write-marker", "snapshot", "verify"])
    parser.add_argument("--expect", help="snapshot JSON to verify against")
    args = parser.parse_args()

    with get_sessionmaker()() as db:
        if args.command == "seed":
            print(json.dumps(seed(db), indent=2, sort_keys=True))
        elif args.command == "write-marker":
            print(write_marker(db))
        elif args.command == "snapshot":
            print(json.dumps(snapshot(db), indent=2, sort_keys=True))
        else:
            if not args.expect:
                parser.error("verify needs --expect")
            with open(args.expect) as f:
                expected = json.load(f)
            result = verify(db, expected)
            print(json.dumps(result, indent=2, sort_keys=True))
            sys.exit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
