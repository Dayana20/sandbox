"""Where the CLI connects: the deployed product unless told otherwise."""

import httpx
import pytest

from documentagent.config import (
    LOCAL_AGENT_URL,
    LOCAL_API_URL,
    PRODUCTION_AGENT_URL,
    PRODUCTION_API_URL,
    Config,
)
from documentagent.main import build_parser
from documentagent.session import MemoryStore
from documentagent.shell import Shell

from conftest import Routes, Terminal, error, respond


@pytest.fixture(autouse=True)
def no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOCUMENTAGENT_API_URL", raising=False)
    monkeypatch.delenv("DOCUMENTAGENT_AGENT_URL", raising=False)


def test_with_nothing_set_it_uses_the_deployed_product() -> None:
    config = Config.from_env()
    assert (config.api_url, config.agent_url) == (PRODUCTION_API_URL, PRODUCTION_AGENT_URL)
    assert config.is_production


def test_local_uses_the_local_stack() -> None:
    config = Config.from_env(local=True)
    assert (config.api_url, config.agent_url) == (LOCAL_API_URL, LOCAL_AGENT_URL)
    assert not config.is_production


def test_an_env_var_wins_over_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCUMENTAGENT_API_URL", "https://lab.example/")
    config = Config.from_env()
    assert (config.api_url, config.agent_url) == ("https://lab.example", "https://lab.example/agent")


def test_a_flag_wins_over_the_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCUMENTAGENT_API_URL", "https://lab.example")
    monkeypatch.setenv("DOCUMENTAGENT_AGENT_URL", "https://lab.example/agent")
    config = Config.from_env("https://other.example", "https://other.example/agent")
    assert (config.api_url, config.agent_url) == ("https://other.example", "https://other.example/agent")


def test_only_the_local_api_url_keeps_the_local_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    # What the README told local users to set before --local existed.
    monkeypatch.setenv("DOCUMENTAGENT_API_URL", LOCAL_API_URL)
    assert Config.from_env().agent_url == LOCAL_AGENT_URL


def test_the_parser_accepts_local() -> None:
    args = build_parser().parse_args(["--local", "health"])
    assert args.local and args.command == "health"


def test_health_counts_a_sign_in_request_as_up_and_a_server_error_as_down() -> None:
    api, agent = "https://reviews.example", "https://reviews.example/agent"
    routes = Routes()
    routes.on("GET", "/health", lambda r: respond(200, {"status": "ok"}))
    routes.on("GET", "/agent/health", lambda r: error(401, "unauthenticated", "Sign in required."))
    terminal = Terminal()
    shell = Shell(Config(api, agent), MemoryStore(), ui=terminal.ui, transport=httpx.MockTransport(routes))
    assert shell.handle("/health") == 0
    out = terminal.read()
    assert "[done] Agent is up (https://reviews.example/agent); sign in to use it" in out
    assert "[failed]" not in out

    routes.on("GET", "/agent/health", lambda r: error(503, "unavailable", "down"))
    assert shell.handle("/health") == 1
    assert "[failed] Agent not reachable: down" in terminal.read()
