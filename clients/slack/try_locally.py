"""Try the Slack bot without Slack, against the local stack.

Plays Slack: signs each request exactly as Slack does, sends it to the real
bot code, and prints what the bot would post in the channel. Buttons become
an [a]pprove / [r]eject prompt, sent back as a signed click.

    python clients/cli/dev/local_stack.py           # terminal 1
    python clients/slack/try_locally.py             # terminal 2, then type commands

Local only: Slack user U_LAYA acts as dev:u_laya (DOCBOT_DEV_SIGN_IN).
"""

import hashlib
import hmac
import json
import sys
import time
from typing import Any
from urllib.parse import urlencode

from fastapi.testclient import TestClient

from docbot.app import Bot, create_app
from docbot.config import BotConfig

SIGNING = "local-demo-signing-secret-not-a-real-one"
USER = "U_LAYA"


def sign(body: bytes, ts: str) -> str:
    return "v0=" + hmac.new(SIGNING.encode(), b"v0:" + ts.encode() + b":" + body, hashlib.sha256).hexdigest()


def show(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Print a Slack message as text; return its buttons."""
    buttons: list[dict[str, Any]] = []
    print()
    for block in message.get("blocks", []):
        if block["type"] == "section":
            print(block["text"]["text"].replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))
        elif block["type"] == "context":
            print("  " + block["elements"][0]["text"])
        elif block["type"] == "actions":
            buttons = block["elements"]
            print("  [ " + " ]  [ ".join(b["text"]["text"] for b in buttons) + " ]")
    return buttons


def main() -> None:
    config = BotConfig("http://127.0.0.1:8000", "http://127.0.0.1:8001", SIGNING, "", dev_sign_in=True)
    config.check()
    posted: list[dict[str, Any]] = []
    bot = Bot(config, post=lambda url, body: posted.append(body))
    client = TestClient(create_app(config, bot))

    def send(path: str, form: dict[str, str]) -> None:
        body = urlencode(form).encode()
        ts = str(int(time.time()))
        reply = client.post(path, content=body, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sign(body, ts)})
        if reply.status_code != 200:
            print(f"bot answered HTTP {reply.status_code}")

    print("Slack, played locally. Type what you'd type after /docagent (help, readiness ATLAS, "
          "review ATLAS 2026-12-05, ask ...). Empty line quits.")
    while True:
        text = input("\n/docagent ").strip()
        if not text:
            return
        send("/slack/commands", {"command": "/docagent", "text": text, "team_id": "T_LOCAL", "user_id": USER,
                                 "response_url": "https://hooks.slack.com/local"})
        buttons: list[dict[str, Any]] = []
        for message in posted:
            buttons = show(message) or buttons
        posted.clear()
        if buttons:
            choice = input("\nClick [a]pprove, [r]eject or Enter to leave it: ").strip().lower()
            pick = {"a": "approve", "r": "reject"}.get(choice[:1])
            if pick:
                button = next(b for b in buttons if b["action_id"] == pick)
                payload = {"type": "block_actions", "team": {"id": "T_LOCAL"}, "user": {"id": USER, "name": "laya"},
                           "response_url": "https://hooks.slack.com/local", "actions": [button]}
                send("/slack/interactions", {"payload": json.dumps(payload)})
                for message in posted:
                    show(message)
                posted.clear()


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit(0)
