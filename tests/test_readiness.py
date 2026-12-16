"""Readiness must fail when the database or its schema cannot serve requests."""

from __future__ import annotations

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.api.routes import ready as ready_route
from app.db import schema
from app.main import app
from services.agent import app as agent_app
from services.agent.config import AgentSettings
from services.agent.model import FakeModel
from services.agent.store import InMemoryRunStore, SqlRunStore

client = TestClient(app)


def migrated(url: str, revision: str = "head") -> None:
    config = Config(str(schema.ALEMBIC_INI))
    config.cmd_opts = type("Options", (), {"x": [f"url={url}"]})()
    command.upgrade(config, revision)


def use(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    engine = create_engine(url)
    monkeypatch.setattr(ready_route, "get_engine", lambda: engine)


def test_the_revisions_are_one_chain_ending_at_the_head():
    known = schema.known_revisions()
    assert known[0] == "0001" and known == sorted(known) and len(set(known)) == len(known)


@pytest.mark.parametrize("revision, state", [(None, "missing"), ("head", "current"), ("older", "behind"), ("9999", "ahead")])
def test_schema_states(revision: str | None, state: str):
    known = schema.known_revisions()
    value = {"head": known[-1], "older": known[-2]}.get(revision or "", revision)
    assert schema.schema_state(value, known) == state


def test_ready_only_for_a_migrated_database(tmp_path, monkeypatch: pytest.MonkeyPatch):
    url = f"sqlite:///{(tmp_path / 'ready.db').as_posix()}"
    use(monkeypatch, url)
    empty = client.get("/health/ready")
    assert empty.status_code == 503 and empty.json()["error"]["code"] == "schema_not_ready"

    migrated(url, schema.known_revisions()[-2])
    behind = client.get("/health/ready")
    assert behind.status_code == 503 and behind.json()["error"]["code"] == "schema_not_ready"
    assert client.get("/health").json() == {"status": "ok"}  # liveness is unaffected

    migrated(url)
    assert client.get("/health/ready").json() == {"status": "ok", "schema": "current"}


def test_a_database_ahead_of_this_release_is_served_after_a_rollback(tmp_path, monkeypatch: pytest.MonkeyPatch):
    url = f"sqlite:///{(tmp_path / 'ahead.db').as_posix()}"
    migrated(url)
    with create_engine(url).begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = '9999'"))
    use(monkeypatch, url)
    assert client.get("/health/ready").json() == {"status": "ok", "schema": "ahead"}


def test_an_unreachable_database_is_not_ready_and_its_url_is_not_logged(
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    use(monkeypatch, "postgresql+psycopg://docstore_app:hunter2-secret@127.0.0.1:1/docstore?connect_timeout=2")
    answer = client.get("/health/ready")
    assert answer.status_code == 503 and answer.json()["error"]["code"] == "database_unavailable"
    assert "hunter2-secret" not in caplog.text + answer.text


# --- the agent ------------------------------------------------------------------


class Answer:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


def agent_client(monkeypatch: pytest.MonkeyPatch, api_status: int, store) -> tuple[TestClient, list[str]]:
    asked: list[str] = []

    def get(url: str, timeout: float) -> Answer:
        asked.append(url)
        return Answer(api_status)

    monkeypatch.setattr(agent_app.requests, "get", get)
    settings = AgentSettings("http://api.test:8000", "fake", None, None, None, 6, 60, 30000, 30)
    built = agent_app.create_app(settings=settings, store=store, model_factory=lambda: FakeModel([]))
    return TestClient(built), asked


def test_the_agent_asks_the_api_whether_it_is_ready_not_merely_alive(monkeypatch: pytest.MonkeyPatch):
    agent, asked = agent_client(monkeypatch, 503, InMemoryRunStore())
    assert agent.get("/health/ready").status_code == 503
    assert asked == ["http://api.test:8000/health/ready"]
    assert agent.get("/health").status_code == 200


def test_the_agent_is_not_ready_without_its_own_table(tmp_path, monkeypatch: pytest.MonkeyPatch):
    from sqlalchemy.orm import sessionmaker

    url = f"sqlite:///{(tmp_path / 'agent.db').as_posix()}"
    store = SqlRunStore(sessionmaker(bind=create_engine(url)))
    agent, _ = agent_client(monkeypatch, 200, store)
    missing = agent.get("/health/ready")
    assert missing.status_code == 503 and "run store" in missing.json()["error"]["message"]
    migrated(url)
    assert agent.get("/health/ready").status_code == 200
