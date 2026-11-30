"""
    The execution API's metrics, its log lines and the write switch, through
    real requests with controlled providers and a SQLite database.
"""

import logging

import pytest

pytest.importorskip("fastapi")

from app.core.config import settings  # noqa: E402
from app.db.models import Approval  # noqa: E402
from app.main import app  # noqa: E402
from app.observability import catalog  # noqa: E402
from scripts.observability import promtext  # noqa: E402
from tests.test_v1_workflows import ALICE, REVIEW, World, client, decide, proposal_for, start  # noqa: E402


@pytest.fixture(autouse=True)
def dev_auth(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def world(tmp_path):
    w = World(f"sqlite:///{tmp_path / 'test.db'}").install()
    w.storage.upload("/projects/ATLAS/notes/standup.md", b"Login bug blocks release")
    w.uploads = 0
    return w


def scrape() -> dict:
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    return promtext.parse(response.text)


def requests_for(samples, route, status_class):
    return promtext.total(samples, "docstore_api_requests_total",
                          lambda lb: lb["route"] == route and lb["status_class"] == status_class)


def test_a_request_is_counted_once_under_its_route_template(world):
    before = scrape()
    created = start(scenario="review_readiness", body_inputs={"project_key": "atlas"}).json()
    client.get(f"/v1/workflows/{created['workflow_id']}", headers=ALICE)
    after = scrape()

    window = promtext.delta(before, after)
    assert requests_for(window, "/v1/workflows/{workflow_id}", "2xx") == 1
    assert requests_for(window, "/v1/workflows", "2xx") == 1
    # The id, the project and the user never become label values.
    text = client.get("/metrics").text
    assert created["workflow_id"] not in text
    assert "atlas" not in text.lower()
    assert "alice" not in text


def test_unknown_urls_and_errors_are_counted_without_their_path(world):
    before = scrape()
    client.get("/projects/SECRET/notes.md")
    client.get("/v1/workflows/wf_missing", headers=ALICE)
    after = scrape()

    window = promtext.delta(before, after)
    assert requests_for(window, "unmatched", "4xx") == 1
    assert requests_for(window, "/v1/workflows/{workflow_id}", "4xx") == 1
    assert "SECRET" not in client.get("/metrics").text


def test_routes_are_split_into_kinds(world):
    before = scrape()
    client.get("/health")
    start(scenario="review_readiness", body_inputs={"project_key": "atlas"}, key="kinds")
    client.get("/v1/whoami", headers=ALICE)
    window = promtext.delta(before, scrape())

    def kind(k):
        return promtext.total(window, "docstore_api_requests_total", lambda lb: lb["kind"] == k)

    assert kind("health") >= 1
    assert kind("provider") == 1
    assert kind("ordinary") == 1


def test_provider_reads_are_timed_per_provider(world):
    before = scrape()
    start(scenario="review_readiness", body_inputs={"project_key": "atlas"}, key="prov")
    window = promtext.delta(before, scrape())

    for provider in ("storage", "issues", "calendar"):
        assert promtext.total(window, "docstore_provider_calls_total",
                              lambda lb, p=provider: lb["provider"] == p and lb["operation"] == "read") == 1


def test_an_approved_write_is_counted_as_a_provider_write(world):
    workflow = start(body_inputs=REVIEW, key="write").json()
    before = scrape()
    assert decide(proposal_for(workflow)).status_code == 200
    window = promtext.delta(before, scrape())

    assert promtext.total(window, "docstore_provider_calls_total",
                          lambda lb: lb["provider"] == "storage" and lb["operation"] == "write" and lb["outcome"] == "ok") == 1
    assert world.uploads == 1


def test_the_access_and_failure_lines_carry_the_release(world, caplog, monkeypatch):
    monkeypatch.setenv("RELEASE", "abc1234")
    with caplog.at_level(logging.INFO):
        client.get("/v1/workflows/wf_missing", headers={**ALICE, "X-Request-ID": "trace-77"})

    access = [r.getMessage() for r in caplog.records if r.name == "app.access"]
    failed = [r.getMessage() for r in caplog.records if r.name == "app.requests"]
    assert access and "release=abc1234" in access[-1] and "request_id=trace-77" in access[-1]
    assert failed and "release=abc1234" in failed[-1] and "request_id=trace-77" in failed[-1]


def test_the_write_switch_stops_approval_before_any_write(world, tmp_path, monkeypatch):
    flag = tmp_path / "writes.paused"
    monkeypatch.setenv("WRITES_PAUSE_FILE", str(flag))
    workflow = start(body_inputs=REVIEW, key="paused").json()
    proposal = proposal_for(workflow)
    paused_before = catalog.DECISIONS.value(decision="approve", outcome="paused")

    flag.touch()
    refused = decide(proposal)

    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "writes_paused"
    assert world.uploads == 0
    assert world.count(Approval) == 0
    assert proposal_for(workflow)["status"] == "awaiting_approval"
    assert catalog.DECISIONS.value(decision="approve", outcome="paused") == paused_before + 1
    # Reads still work while paused.
    assert client.get(f"/v1/workflows/{workflow['workflow_id']}", headers=ALICE).status_code == 200
    assert "docstore_writes_paused{service=\"api\"} 1" in client.get("/metrics").text

    # Re-enabling is the operator removing the file; the same proposal then saves once.
    flag.unlink()
    approved = decide(proposal)
    assert approved.status_code == 200
    assert world.uploads == 1
    assert decide(proposal).status_code == 200  # a repeated click does not write again
    assert world.uploads == 1


def test_reject_still_works_while_writes_are_paused(world, tmp_path, monkeypatch):
    monkeypatch.setenv("WRITES_PAUSED", "1")
    workflow = start(body_inputs=REVIEW, key="reject").json()

    response = decide(proposal_for(workflow), decision="reject")

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert world.uploads == 0
