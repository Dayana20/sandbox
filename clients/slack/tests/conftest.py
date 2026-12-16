import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

CLI = Path(__file__).resolve().parents[2] / "cli"
sys.path.insert(0, str(CLI))

from dev.stack import AGENT_HOST, API_HOST, Stack, transport  # noqa: E402
from docbot.app import Bot, create_app  # noqa: E402
from docbot.config import BotConfig  # noqa: E402
from services.agent.model import FakeModel  # noqa: E402

SIGNING = "test-signing-secret-0123456789"
RESPONSE_URL = "https://hooks.slack.com/commands/T1/123/abc"


def sign(body: bytes, ts: str) -> str:
    import hashlib
    import hmac

    return "v0=" + hmac.new(SIGNING.encode(), b"v0:" + ts.encode() + b":" + body, hashlib.sha256).hexdigest()


class Slack:
    """Plays Slack: signs requests to the bot and collects what the bot posts back."""

    def __init__(self, stack: Stack, scripts: list[list[Any]] | None = None) -> None:
        self.stack = stack
        self.posted: list[dict[str, Any]] = []
        self.scripts = list(scripts or [])
        self.started = False
        config = BotConfig(f"http://{API_HOST}", f"http://{AGENT_HOST}", SIGNING, "x" * 40, dev_sign_in=True)
        agent = stack.agent(self.next_model)
        self.bot = Bot(config, transport=transport({API_HOST: stack.api, AGENT_HOST: agent}),
                       post=lambda url, body: self.posted.append({"url": url, **body}))
        self.client = TestClient(create_app(config, self.bot))

    def next_model(self) -> FakeModel:
        if not self.started:
            self.started = True
            return FakeModel([])
        return FakeModel(self.scripts.pop(0) if self.scripts else [])

    def send(self, path: str, body: bytes, *, ts: str | None = None, signature: str | None = None) -> Any:
        ts = ts or str(int(time.time()))
        return self.client.post(path, content=body, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Slack-Request-Timestamp": ts, "X-Slack-Signature": signature or sign(body, ts),
        })

    def command(self, text: str, user: str = "U_LAYA") -> Any:
        body = urlencode({"command": "/docagent", "text": text, "team_id": "T1", "user_id": user,
                          "response_url": RESPONSE_URL}).encode()
        return self.send("/slack/commands", body)

    def click(self, button: dict[str, Any], user: str = "U_LAYA") -> Any:
        payload = {"type": "block_actions", "team": {"id": "T1"}, "user": {"id": user, "name": user.lower()},
                   "response_url": RESPONSE_URL, "actions": [button]}
        return self.send("/slack/interactions", urlencode({"payload": json.dumps(payload)}).encode())

    def text(self) -> str:
        """Everything posted so far, as plain text, then forget it."""
        out = json.dumps(self.posted, ensure_ascii=False)
        self.posted.clear()
        return out

    def buttons(self) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        for message in self.posted:
            for block in message.get("blocks", []):
                for element in block.get("elements", []) if block.get("type") == "actions" else []:
                    found[element["action_id"]] = element
        return found


def make_stack(tmp_path: Path, **failures: Any) -> Iterator[Stack]:
    from app.core.config import settings

    previous = settings.auth_mode
    stack = Stack(f"sqlite:///{tmp_path / 'slack.db'}", **failures).install()
    try:
        yield stack
    finally:
        stack.uninstall()
        settings.auth_mode = previous


@pytest.fixture(autouse=True)
def switches_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AGENT_PAUSE_FILE", str(tmp_path / "agent.paused"))
    monkeypatch.setenv("WRITES_PAUSE_FILE", str(tmp_path / "writes.paused"))


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[Stack]:
    yield from make_stack(tmp_path)


@pytest.fixture
def slack(stack: Stack) -> Slack:
    return Slack(stack)
