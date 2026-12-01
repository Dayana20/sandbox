import io
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any

import httpx
import pytest
from rich.console import Console

from dev.stack import AGENT_HOST, API_HOST, Stack, transport
from documentagent.config import Config
from documentagent.session import MemoryStore
from documentagent.shell import Shell, Ui
from services.agent.model import FakeModel, ModelTurn

Handler = Callable[[httpx.Request], httpx.Response]
Script = Sequence[ModelTurn | Callable[[Sequence[dict[str, Any]]], ModelTurn]]


def respond(status: int, body: Any, request_id: str | None = "req-123") -> httpx.Response:
    headers = {"X-Request-ID": request_id} if request_id else {}
    return httpx.Response(status, json=body, headers=headers)


def error(status: int, code: str, message: str = "provider said no") -> httpx.Response:
    return respond(status, {"error": {"code": code, "message": message}})


class Routes:
    """A tiny scripted server: (method, path) -> handler, and a log of requests."""

    def __init__(self) -> None:
        self.handlers: dict[tuple[str, str], Handler] = {}
        self.requests: list[httpx.Request] = []

    def on(self, method: str, path: str, handler: Handler) -> None:
        self.handlers[(method, path)] = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        handler = self.handlers.get((request.method, request.url.path))
        if handler is None:
            return error(404, "not_found", f"No such endpoint: {request.method} {request.url.path}")
        return handler(request)


class Terminal:
    """A Ui whose answers are scripted and whose output is captured as plain text."""

    def __init__(self) -> None:
        self.buffer = io.StringIO()
        self.answers: list[str] = []
        self.prompts: list[str] = []
        console = Console(file=self.buffer, width=120, color_system=None, highlight=False)
        self.ui = Ui(console, ask=self._ask)

    def _ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def read(self) -> str:
        text = self.buffer.getvalue()
        self.buffer.seek(0)
        self.buffer.truncate()
        return re.sub(r"[ \t]+\n", "\n", text)


class Cli:
    """The CLI wired to the team's real API and agent (fake providers, scripted model)."""

    def __init__(self, stack: Stack, scripts: list[Script]) -> None:
        self.stack = stack
        self.scripts = list(scripts)
        self.started = False
        self.terminal = Terminal()
        agent = stack.agent(self.next_model)
        self.shell = Shell(
            Config(f"http://{API_HOST}", f"http://{AGENT_HOST}"), MemoryStore(), ui=self.terminal.ui,
            transport=transport({API_HOST: stack.api, AGENT_HOST: agent}), sleep=lambda _: None, poll_interval=0,
        )

    def next_model(self) -> FakeModel:
        # One model per agent run, each with its own script. The agent also
        # builds one at startup to check its settings; that one is never used.
        if not self.started:
            self.started = True
            return FakeModel([])
        return FakeModel(self.scripts.pop(0) if self.scripts else [])

    def run(self, line: str, answers: Iterable[str] = ()) -> tuple[int, str]:
        self.terminal.answers.extend(answers)
        code = self.shell.handle(line)
        return code, self.terminal.read()

    def login(self, name: str = "alice") -> None:
        code, out = self.run(f"/login {name}")
        assert code == 0, out


@pytest.fixture(autouse=True)
def switches_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    # Same as the team's tests: a stop-switch file on this machine must not pause tests.
    monkeypatch.setenv("AGENT_PAUSE_FILE", str(tmp_path / "agent.paused"))
    monkeypatch.setenv("WRITES_PAUSE_FILE", str(tmp_path / "writes.paused"))
    monkeypatch.delenv("AGENT_PAUSED", raising=False)
    monkeypatch.delenv("WRITES_PAUSED", raising=False)


def make_stack(tmp_path: Any, **failures: Any) -> Iterator[Stack]:
    from app.core.config import settings

    previous = settings.auth_mode
    stack = Stack(f"sqlite:///{tmp_path / 'cli.db'}", **failures).install()
    try:
        yield stack
    finally:
        stack.uninstall()
        settings.auth_mode = previous


@pytest.fixture
def stack(tmp_path: Any) -> Iterator[Stack]:
    yield from make_stack(tmp_path)


@pytest.fixture
def cli(stack: Stack) -> Cli:
    return Cli(stack, [])
