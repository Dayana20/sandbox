"""
    When the workflow database cannot be reached, the API answers 503
    database_unavailable quickly, and no provider is called (Phase 3 DB-04).
"""

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes import v1_workflows
from app.core.config import settings
from app.db.session import get_db
from app.main import app

client = TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def unreachable_database(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    # Nothing listens on port 1; the 1 s timeout bounds the wait.
    engine = create_engine("postgresql+psycopg://x:y@127.0.0.1:1/none", connect_args={"connect_timeout": 1})
    Session = sessionmaker(bind=engine)
    calls = []

    def db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    def provider():
        calls.append("provider")
        raise AssertionError("no provider may be called without the database")

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[v1_workflows.storage_factory] = lambda: provider
    app.dependency_overrides[v1_workflows.issues_factory] = lambda: provider
    app.dependency_overrides[v1_workflows.calendar_factory] = lambda: provider
    yield calls
    app.dependency_overrides.clear()


def test_unreachable_database_is_a_fast_503(unreachable_database):
    started = time.monotonic()
    response = client.post(
        "/v1/workflows",
        headers={"Authorization": "Bearer dev:alice"},
        json={"scenario": "review_readiness", "inputs": {"project_key": "atlas"}, "idempotency_key": "k"},
    )

    assert response.status_code == 503
    assert response.json() == {"error": {"code": "database_unavailable", "message": "The service database is unavailable; try again shortly"}}
    assert time.monotonic() - started < 5
    assert unreachable_database == []
