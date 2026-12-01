"""
    The real API and agent code with controlled providers and a scripted
    model, for repeatable load, overload and failure tests on a laptop. No
    Dropbox, no Google, no Trello, no model key, no spend.

        export ENV=development AUTH_MODE=dev DATABASE_URL=sqlite:///./load-api.db
        alembic upgrade head
        uvicorn scripts.observability.fake_stack:api_app --factory --port 8000 --no-access-log
        uvicorn scripts.observability.fake_stack:agent_app --factory --port 8001 --no-access-log

    Only the providers and the model are replaced. Routing, sign-in, the
    workflow engine, the database, the agent loop, the admission limit and the
    stop switches are the real code, so their timings and metrics are real.

    Knobs (read at start; restart to change):
      FAKE_PROVIDER_DELAY_MS   extra time for each storage read (default 50)
      FAKE_PROVIDER_FAIL_EVERY every Nth storage read fails with a provider error (0 = never)
      FAKE_MODEL_DELAY_MS      time for each model turn (default 300)
      FAKE_MODEL_FAIL          1 = every model call fails (to test the agent_failures alert)
"""

import itertools
import os
import re
import threading
import time
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI


def _refuse_production() -> None:
    if os.getenv("ENV", "development") == "production":
        raise RuntimeError("The fake stack is for local tests only; ENV is production.")


def _ms(name: str, default: int) -> float:
    return int(os.getenv(name, str(default))) / 1000


def api_app() -> FastAPI:
    _refuse_production()
    if os.getenv("AUTH_MODE") != "dev":
        raise RuntimeError("Set AUTH_MODE=dev: the load test signs in as dev users.")

    from app.api.routes import v1_workflows
    from app.errors import ProviderError
    from app.integrations.calendar import InMemoryCalendarService, _MappedCalendarService
    from app.integrations.issue_tracker import InMemoryIssueProvider, _MappedIssueProvider
    from app.main import app
    from tests.fakes import FakeDocumentStorage

    storage = FakeDocumentStorage()
    delay = _ms("FAKE_PROVIDER_DELAY_MS", 50)
    fail_every = int(os.getenv("FAKE_PROVIDER_FAIL_EVERY", "0"))
    counter = itertools.count(1)
    lock = threading.Lock()
    original = storage.list_files

    def list_files(path: str, *args: Any, **kwargs: Any) -> Any:
        time.sleep(delay)
        with lock:
            n = next(counter)
        if fail_every and n % fail_every == 0:
            raise ProviderError("Injected storage failure")
        return original(path, *args, **kwargs)

    storage.list_files = list_files  # type: ignore[method-assign]
    # The calendar and issue tracker are the in-memory ones whatever .env
    # says, so a load test can never reach Team 5's or Team 4's real services.
    calendar = _MappedCalendarService(InMemoryCalendarService())
    issues = _MappedIssueProvider(InMemoryIssueProvider())
    app.dependency_overrides[v1_workflows.storage_factory] = lambda: (lambda: storage)
    app.dependency_overrides[v1_workflows.calendar_factory] = lambda: (lambda: calendar)
    app.dependency_overrides[v1_workflows.issues_factory] = lambda: (lambda: issues)
    return app


class ScriptedModel:
    """
        Plays a model that does the S2 readiness check for the project key in
        the message, then answers. Reports fixed token counts so the cost and
        token metrics have something real to add up.
    """

    name = "scripted-load-model"
    _KEY = re.compile(r"\b(LT[A-Z0-9]{1,30})\b")

    def __init__(self, delay: float, fail: bool):
        self.delay = delay
        self.fail = fail

    def next_turn(self, system: str, messages: Sequence[dict[str, Any]], tools: Sequence[Any]) -> Any:
        from services.agent.model import ModelError, ModelTurn, ToolCall

        time.sleep(self.delay)
        if self.fail:
            raise ModelError("injected model failure")
        last = messages[-1]
        if last["role"] == "user":
            match = self._KEY.search(last["content"])
            if not match:
                return ModelTurn(tool_calls=[ToolCall("c1", "ask_user", {"question": "Which project?"})],
                                 input_tokens=900, output_tokens=30)
            return ModelTurn(tool_calls=[ToolCall("c1", "review_readiness", {"project_key": match.group(1)})],
                             input_tokens=900, output_tokens=40)
        return ModelTurn(text="Here is what is missing for the review.", input_tokens=1400, output_tokens=60)


def agent_app() -> FastAPI:
    _refuse_production()
    from services.agent.app import create_app
    from services.agent.config import load_settings
    from services.agent.store import InMemoryRunStore, SqlRunStore

    store: Any
    if os.getenv("FAKE_AGENT_STORE", "memory") == "sql":
        from app.db.session import get_sessionmaker

        store = SqlRunStore(get_sessionmaker())
    else:
        # SQLite allows one writer at a time; the load test would measure
        # that lock, not the agent. Use FAKE_AGENT_STORE=sql with PostgreSQL.
        store = InMemoryRunStore()

    delay = _ms("FAKE_MODEL_DELAY_MS", 300)
    fail = os.getenv("FAKE_MODEL_FAIL", "0") == "1"
    return create_app(load_settings(), store=store, model_factory=lambda: ScriptedModel(delay, fail))
