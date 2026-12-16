"""The team's real execution API and agent service, with fake providers.

Used by the CLI tests and by dev/local_stack.py. Everything the CLI talks to
is the real code on hw3-milestone2 (app.main, services.agent); only Dropbox,
Trello and Google Calendar are replaced by the in-memory fakes the team's own
tests use, so no accounts or keys are needed.
"""

import sys
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from app.api.routes import v1_workflows  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db.models import Base  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.dependencies import get_document_storage  # noqa: E402
from app.integrations.calendar import InMemoryCalendarService, _MappedCalendarService, get_calendar_service  # noqa: E402
from app.integrations.issue_tracker import InMemoryIssueProvider, _MappedIssueProvider, get_issue_provider  # noqa: E402
from app.main import app as api_app  # noqa: E402
from services.agent.api_client import HttpExecutionApi  # noqa: E402
from services.agent.app import create_app as create_agent_app  # noqa: E402
from services.agent.config import AgentSettings  # noqa: E402
from services.agent.model import Model  # noqa: E402
from services.agent.store import InMemoryRunStore  # noqa: E402
from tests.fakes import FakeDocumentStorage  # noqa: E402

API_HOST = "api.test"
AGENT_HOST = "agent.test"

SEED_NOTES = {
    "/projects/ATLAS/notes/standup.md": "Login bug blocks the release\nOwner: Sam",
    "/projects/ATLAS/notes/risks.md": "Vendor contract ends Dec 15",
    "/projects/BOREALIS/notes/kickoff.md": "Kickoff done; scope agreed",
}
SEED_ISSUES = ["[ATLAS] Fix login", "[ATLAS] Write release notes", "[BOREALIS] Pick a vendor"]


class Stack:
    def __init__(
        self,
        db_url: str,
        *,
        issue_failures: Mapping[str, Exception] | None = None,
        calendar_failures: Mapping[str, Exception] | None = None,
    ) -> None:
        settings.auth_mode = "dev"
        self.storage = FakeDocumentStorage()
        self.calendar = InMemoryCalendarService(calendar_failures)
        self.issues = InMemoryIssueProvider(issue_failures)
        for path, text in SEED_NOTES.items():
            self.storage.upload(path, text.encode())
        for title in SEED_ISSUES:
            self.issues.create_issue(title)

        engine = create_engine(db_url)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine, expire_on_commit=False)
        self.api = api_app

    def install(self) -> "Stack":
        """Point the real API's dependencies at the fakes and this database."""

        def db() -> Iterator[Session]:
            session = self.sessions()
            try:
                yield session
            finally:
                session.close()

        overrides: dict[Callable[..., Any], Callable[..., Any]] = {
            get_db: db,
            get_document_storage: lambda: self.storage,
            get_calendar_service: lambda: _MappedCalendarService(self.calendar),
            get_issue_provider: lambda: _MappedIssueProvider(self.issues),
            v1_workflows.storage_factory: lambda: (lambda: self.storage),
            v1_workflows.calendar_factory: lambda: (lambda: _MappedCalendarService(self.calendar)),
            v1_workflows.issues_factory: lambda: (lambda: _MappedIssueProvider(self.issues)),
        }
        self.api.dependency_overrides.update(overrides)
        return self

    def uninstall(self) -> None:
        self.api.dependency_overrides.clear()

    def agent(self, model_factory: Callable[[], Model], api_url: str | None = None) -> FastAPI:
        """The real agent service with a given model. With no api_url it calls the API in-process."""
        agent_settings = AgentSettings(
            execution_api_url=api_url or f"http://{API_HOST}", model_provider="fake", model_name=None,
            anthropic_api_key=None, openai_api_key=None, max_steps=6, max_seconds=60,
            max_total_tokens=30000, request_timeout_seconds=30, shared_storage=True,
        )
        in_process = TestClient(self.api) if api_url is None else None

        def api_factory(authorization: str) -> HttpExecutionApi:
            api = HttpExecutionApi(agent_settings.execution_api_url, authorization, shared_storage=True)
            if in_process is not None:
                api.session = _Forward(in_process, authorization)  # type: ignore[assignment]
            return api

        return create_agent_app(agent_settings, store=InMemoryRunStore(), api_factory=api_factory,
                                model_factory=model_factory)


class _Forward:
    """Looks like requests.Session to the agent, but calls the API app in-process."""

    def __init__(self, client: TestClient, authorization: str) -> None:
        self.client, self.authorization = client, authorization

    def request(self, method: str, url: str, timeout: Any = None, headers: dict[str, str] | None = None,
                **kwargs: Any) -> Any:
        path = url.split(API_HOST, 1)[-1]
        return self.client.request(method, path, headers={**(headers or {}), "Authorization": self.authorization},
                                   **kwargs)


def transport(apps: Mapping[str, FastAPI]) -> httpx.MockTransport:
    """Send the CLI's HTTP requests to in-process apps, chosen by host name."""
    clients = {host: TestClient(app, raise_server_exceptions=False) for host, app in apps.items()}

    def forward(request: httpx.Request) -> httpx.Response:
        client = clients[request.url.host]
        r = client.request(request.method, request.url.path, params=request.url.params,
                           content=request.content, headers=dict(request.headers))
        return httpx.Response(r.status_code, content=r.content, headers=dict(r.headers))

    return httpx.MockTransport(forward)
