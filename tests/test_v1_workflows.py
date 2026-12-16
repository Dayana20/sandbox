"""
    Fixed workflow API (C1), proposals and approvals (C5) and their database
    state (HW3-04, HW3-05). Controlled providers, a real SQLite database,
    no network.
"""

from datetime import timedelta

import pytest
from calendar_contract import CalendarError
from calendar_contract import ErrorCode as CalendarCode
from fastapi.testclient import TestClient
from issue_tracker_contract import ErrorCode as IssueCode
from issue_tracker_contract import ServiceError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.api.routes import v1_workflows
from app.core.config import settings
from app.db.models import Approval, AuditEvent, Base, Proposal, TrackedEvent
from app.db.session import get_db
from app.errors import PermissionDeniedError, ProviderError
from app.integrations.calendar import InMemoryCalendarService, _MappedCalendarService
from app.integrations.issue_tracker import InMemoryIssueProvider, _MappedIssueProvider
from app.main import app
from tests.fakes import FakeDocumentStorage

client = TestClient(app)

ALICE = {"Authorization": "Bearer dev:alice"}
BOB = {"Authorization": "Bearer dev:bob"}
REVIEW = {"project_key": "atlas", "review_date": "2026-12-04"}
MEETING = {"start": "2026-12-04T15:00:00-05:00", "end": "2026-12-04T15:30:00-05:00"}


class World:
    """Controlled storage, calendar and issue tracker, plus the database."""

    def __init__(self, db_url: str, issue_failures=None, calendar_failures=None):
        self.storage = FakeDocumentStorage()
        self.calendar = InMemoryCalendarService(calendar_failures)
        self.issues = InMemoryIssueProvider(issue_failures)
        self.engine = create_engine(db_url)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.uploads = 0
        original = self.storage.upload

        def counting_upload(path, content):
            self.uploads += 1
            return original(path, content)

        self.storage.upload = counting_upload  # type: ignore[method-assign]

    def install(self):
        def db():
            session = self.Session()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_db] = db
        app.dependency_overrides[v1_workflows.storage_factory] = lambda: (lambda: self.storage)
        app.dependency_overrides[v1_workflows.calendar_factory] = lambda: (lambda: _MappedCalendarService(self.calendar))
        app.dependency_overrides[v1_workflows.issues_factory] = lambda: (lambda: _MappedIssueProvider(self.issues))
        return self

    def count(self, model):
        with self.Session() as s:
            return s.scalar(select(func.count()).select_from(model))


@pytest.fixture(autouse=True)
def dev_auth(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def world(tmp_path):
    w = World(f"sqlite:///{tmp_path / 'test.db'}").install()
    w.storage.upload("/projects/ATLAS/notes/standup.md", b"Login bug blocks release\nmore")
    w.issues.create_issue("[ATLAS] Fix login")
    w.issues.create_issue("ATLAS: write release notes")
    w.issues.create_issue("[ZEUS] unrelated")
    w.uploads = 0
    return w


def start(body_inputs=REVIEW, key="k1", headers=ALICE, scenario="prepare_project_review"):
    return client.post("/v1/workflows", headers=headers, json={"scenario": scenario, "inputs": body_inputs, "idempotency_key": key})


def decide(proposal, decision="approve", headers=ALICE, version=None, proposal_hash=None):
    return client.post(
        f"/v1/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json={
            "decision": decision,
            "proposal_version": version or proposal["version"],
            "proposal_hash": proposal_hash or proposal["proposal_hash"],
        },
    )


def proposal_for(workflow, headers=ALICE):
    return client.get(f"/v1/proposals/{workflow['proposal_id']}", headers=headers).json()


# --- identity ------------------------------------------------------------------


def test_requests_without_sign_in_are_refused(world):
    response = client.post("/v1/workflows", json={"scenario": "review_readiness", "inputs": {"project_key": "atlas"}, "idempotency_key": "x"})

    assert response.status_code == 401
    assert world.count(Proposal) == 0


# --- S1: prepare a project review -------------------------------------------------


def test_review_reads_three_verticals_and_waits_for_approval(world):
    response = start()

    assert response.status_code == 201
    workflow = response.json()
    assert workflow["status"] == "awaiting_approval"
    assert [(s["name"], s["status"]) for s in workflow["steps"]] == [
        ("read_storage", "completed"), ("read_issues", "completed"), ("read_calendar", "completed"),
    ]
    proposal = proposal_for(workflow)
    action = proposal["payload"]["actions"][0]
    assert action["type"] == "storage.create"
    assert action["path"] == "/projects/ATLAS/reviews/2026-12-04.md"
    assert "[ATLAS] Fix login" in action["content"]
    assert "ATLAS: write release notes" in action["content"]
    assert "ZEUS" not in action["content"]
    assert "Login bug blocks release" in action["content"]
    assert world.uploads == 0  # nothing written before approval


def test_approval_saves_the_exact_document_and_verifies_it(world):
    workflow = start().json()
    proposal = proposal_for(workflow)

    response = decide(proposal)

    assert response.status_code == 200
    decided = response.json()
    assert decided["status"] == "verified_completed"
    assert decided["outcome"]["actions"][0]["status"] == "verified"
    saved = world.storage.download("/projects/ATLAS/reviews/2026-12-04.md").decode()
    assert saved == proposal["payload"]["actions"][0]["content"]
    final = client.get(f"/v1/workflows/{workflow['workflow_id']}", headers=ALICE).json()
    assert final["status"] == "completed"


def test_same_idempotency_key_returns_the_first_workflow(world):
    first = start()
    second = start()

    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["workflow_id"] == second.json()["workflow_id"]
    assert world.count(Proposal) == 1


def test_reused_key_with_a_different_request_is_refused(world):
    start()

    response = start({**REVIEW, "review_date": "2026-12-11"})

    assert response.status_code == 409
    assert world.count(Proposal) == 1


@pytest.mark.parametrize(
    "inputs",
    [{"project_key": "../etc", "review_date": "2026-12-04"}, {"project_key": "ATLAS", "review_date": "Friday"}, {"project_key": "ATLAS", "review_date": "2026-12-04", "user_id": "bob"}],
    ids=["bad key", "bad date", "unknown input"],
)
def test_bad_inputs_are_refused_before_any_provider_call(world, inputs):
    response = start(inputs)

    assert response.status_code == 400
    assert world.count(Proposal) == 0


# --- approval rules ---------------------------------------------------------------


def test_approval_must_name_the_current_hash(world):
    proposal = proposal_for(start().json())

    response = decide(proposal, proposal_hash="0" * 64)

    assert response.status_code == 409
    assert world.uploads == 0
    assert world.count(Approval) == 0


def test_repeated_approval_writes_once(world):
    proposal = proposal_for(start().json())

    first = decide(proposal)
    second = decide(proposal)

    assert first.json()["status"] == second.json()["status"] == "verified_completed"
    assert world.uploads == 1
    assert world.count(Approval) == 1


def test_rejection_writes_nothing_and_cannot_be_reversed(world):
    workflow = start().json()
    proposal = proposal_for(workflow)

    assert decide(proposal, "reject").json()["status"] == "rejected"
    assert decide(proposal, "approve").status_code == 409
    assert world.uploads == 0
    assert client.get(f"/v1/workflows/{workflow['workflow_id']}", headers=ALICE).json()["status"] == "cancelled"


def test_cancel_stops_a_pending_approval(world):
    workflow = start().json()
    proposal = proposal_for(workflow)

    cancelled = client.post(f"/v1/workflows/{workflow['workflow_id']}/cancel", headers=ALICE)

    assert cancelled.json()["status"] == "cancelled"
    assert decide(proposal).status_code == 409
    assert world.uploads == 0


def test_expired_proposal_cannot_be_approved(world):
    proposal = proposal_for(start().json())
    with world.Session() as s:
        row = s.get(Proposal, proposal["proposal_id"])
        row.expires_at = row.expires_at - timedelta(days=2)
        s.commit()

    response = decide(proposal)

    assert response.status_code == 409
    assert world.uploads == 0
    assert client.get(f"/v1/proposals/{proposal['proposal_id']}", headers=ALICE).json()["status"] == "expired"


# --- isolation ----------------------------------------------------------------------


def test_another_user_cannot_see_or_approve(world):
    workflow = start().json()
    proposal = proposal_for(workflow)

    assert client.get(f"/v1/workflows/{workflow['workflow_id']}", headers=BOB).status_code == 404
    assert client.get(f"/v1/proposals/{proposal['proposal_id']}", headers=BOB).status_code == 404
    assert decide(proposal, headers=BOB).status_code == 404
    assert client.post(f"/v1/workflows/{workflow['workflow_id']}/cancel", headers=BOB).status_code == 404
    assert world.uploads == 0
    assert world.count(Approval) == 0


def test_users_have_separate_idempotency_keys(world):
    alice = start(key="same").json()
    bob = start(key="same", headers=BOB).json()

    assert alice["workflow_id"] != bob["workflow_id"]


# --- step failures --------------------------------------------------------------------


def test_failed_read_stops_the_review_and_names_the_step(tmp_path):
    w = World(f"sqlite:///{tmp_path / 'f.db'}", issue_failures={"list_issues": ServiceError(IssueCode.ACCESS_DENIED, "no", provider_involved=True)}).install()

    workflow = start().json()

    assert workflow["status"] == "failed"
    assert workflow["error"]["step"] == "read_issues"
    assert workflow["error"]["code"] == "permission_denied"
    assert workflow["proposal_id"] is None
    assert w.count(Proposal) == 0


def test_readiness_reports_what_it_could_read(tmp_path):
    World(f"sqlite:///{tmp_path / 'r.db'}", issue_failures={"list_issues": ServiceError(IssueCode.PROVIDER_ERROR, "down", provider_involved=True)}).install()

    workflow = start({"project_key": "atlas"}, scenario="review_readiness").json()

    assert workflow["status"] == "partially_completed"
    assert workflow["result"]["unknown"] == ["issues"]
    issues_step = next(s for s in workflow["steps"] if s["name"] == "read_issues")
    assert issues_step["error"]["retryable"] is True
    assert "No notes in /projects/ATLAS/notes" in workflow["result"]["missing"]


# --- uncertain writes -----------------------------------------------------------------------


def test_write_that_succeeded_despite_an_error_is_reconciled(world):
    proposal = proposal_for(start().json())
    real_upload = world.storage.upload

    def upload_then_time_out(path, content):
        real_upload(path, content)
        raise ProviderError("Dropbox timed out")

    world.storage.upload = upload_then_time_out

    result = decide(proposal).json()

    assert result["status"] == "verified_completed"


def test_write_that_did_not_happen_is_reported_failed(world):
    proposal = proposal_for(start().json())

    def time_out(path, content):
        raise ProviderError("Dropbox timed out")

    world.storage.upload = time_out

    result = decide(proposal).json()

    assert result["status"] == "failed"
    assert result["outcome"]["actions"][0]["error"]["code"] == "not_found"


def test_write_refused_by_storage_is_failed(world):
    proposal = proposal_for(start().json())

    def refuse(path, content):
        raise PermissionDeniedError("No write permission")

    world.storage.upload = refuse

    assert decide(proposal).json()["status"] == "failed"


# --- the three verticals together ------------------------------------------------------------


def test_scheduled_meeting_is_tracked_and_read_by_later_reviews(world):
    workflow = start({**REVIEW, "schedule_meeting": MEETING}).json()
    proposal = proposal_for(workflow)
    assert [a["type"] for a in proposal["payload"]["actions"]] == ["storage.create", "calendar.create"]

    result = decide(proposal).json()

    assert result["status"] == "verified_completed"
    assert world.count(TrackedEvent) == 1
    readiness = start({"project_key": "atlas"}, key="k2", scenario="review_readiness").json()
    assert readiness["result"]["meetings"][0]["title"] == "ATLAS project review"
    assert "No review meeting scheduled through this service" not in readiness["result"]["missing"]


def test_calendar_failure_after_saving_is_partial(tmp_path):
    w = World(f"sqlite:///{tmp_path / 'p.db'}", calendar_failures={"create": CalendarError(CalendarCode.ACCESS_DENIED, "no", retryable=False)}).install()
    proposal = proposal_for(start({**REVIEW, "schedule_meeting": MEETING}).json())

    result = decide(proposal).json()

    assert result["status"] == "partially_completed"
    assert [a["status"] for a in result["outcome"]["actions"]] == ["verified", "failed"]
    assert w.uploads == 1


# --- durability ------------------------------------------------------------------------------


def test_pending_approval_survives_a_restart(tmp_path):
    url = f"sqlite:///{tmp_path / 'restart.db'}"
    first = World(url).install()
    first.storage.upload("/projects/ATLAS/notes/a.md", b"note")
    proposal = proposal_for(start().json())
    first.engine.dispose()

    # A new process: fresh engine and providers, same database file.
    second = World(url).install()
    second.storage.files = first.storage.files
    second.storage.folders = first.storage.folders

    assert decide(proposal).json()["status"] == "verified_completed"


def test_actions_are_audited_without_content(world):
    proposal = proposal_for(start().json())
    decide(proposal)

    with world.Session() as s:
        rows = s.scalars(select(AuditEvent)).all()
    assert [r.action for r in rows] == ["workflow.prepare_project_review", "proposal.execute"]
    assert all("ATLAS" not in (r.target or "") for r in rows)
