"""The Slack bot against the team's real API and agent (fake providers, scripted model).

Same workflows as the CLI, as a second interface: Slack -> bot -> API/agent.
"""

import json
import time
from pathlib import Path
from typing import Any

import httpx
from conftest import RESPONSE_URL, SIGNING, Slack, make_stack
from fastapi.testclient import TestClient
from issue_tracker_contract import ErrorCode as IssueCode
from issue_tracker_contract import ServiceError

from docbot.app import Bot, create_app
from docbot.config import BotConfig
from services.agent.model import ModelTurn, ToolCall

REVIEW_PATH = "/projects/ATLAS/reviews/2026-12-05.md"


def test_unsigned_or_old_requests_are_refused_before_any_work(slack: Slack) -> None:
    body = b"command=%2Fdocagent&text=readiness+ATLAS&team_id=T1&user_id=U_LAYA"
    assert slack.send("/slack/commands", body, signature="v0=" + "0" * 64).status_code == 401
    assert slack.send("/slack/commands", body, ts=str(int(time.time()) - 400)).status_code == 401
    assert slack.posted == []


def test_help(slack: Slack) -> None:
    assert slack.command("help").json()["text"] == "🦉 On it..."
    assert "/docagent readiness ATLAS" in slack.text()


def test_readiness(slack: Slack) -> None:
    slack.command("readiness atlas")

    out = slack.text()
    assert "Read project notes (Dropbox)" in out and "Read open issues (Trello)" in out
    assert "Notes: 2" in out and "Open issues: 2" in out
    assert "No review meeting scheduled" in out
    assert "(O,O)" in out and "(^,^)" not in out  # calm owl: something is missing
    assert RESPONSE_URL in out


def test_review_then_approve_saves_exactly_the_shown_version(slack: Slack) -> None:
    slack.command("review ATLAS 2026-12-05")

    buttons = slack.buttons()
    out = slack.text()
    assert "Proposed change (nothing saved yet)" in out and REVIEW_PATH in out and "Fix login" in out
    assert REVIEW_PATH not in slack.stack.storage.files

    slack.click(buttons["approve"])

    out = slack.text()
    assert "Saved, and checked by reading it back" in out and "by u_laya" in out
    assert '"replace_original": true' in out
    assert REVIEW_PATH in slack.stack.storage.files


def test_reject_saves_nothing(slack: Slack) -> None:
    slack.command("review ATLAS 2026-12-05")
    buttons = slack.buttons()
    slack.text()

    slack.click(buttons["reject"])

    assert "rejected" in slack.text()
    assert REVIEW_PATH not in slack.stack.storage.files


def test_a_tampered_button_is_refused_by_the_api(slack: Slack) -> None:
    slack.command("review ATLAS 2026-12-05")
    approve = slack.buttons()["approve"]
    slack.text()
    choice = json.loads(approve["value"])
    choice["h"] = "0" * 64

    slack.click({**approve, "value": json.dumps(choice)})

    assert "[error]" in slack.text()
    assert REVIEW_PATH not in slack.stack.storage.files


def test_someone_else_cannot_approve_my_proposal(slack: Slack) -> None:
    slack.command("review ATLAS 2026-12-05", user="U_LAYA")
    approve = slack.buttons()["approve"]
    slack.text()

    slack.click(approve, user="U_BOB")

    assert "[error]" in slack.text()
    assert REVIEW_PATH not in slack.stack.storage.files


def test_a_failed_step_is_named_and_nothing_is_proposed(tmp_path: Path) -> None:
    down = ServiceError(IssueCode.PROVIDER_ERROR, "Trello is down", provider_involved=True)
    for stack in make_stack(tmp_path, issue_failures={"list_issues": down}):
        slack = Slack(stack)
        slack.command("review ATLAS 2026-12-05")

        out = slack.text()
        assert "[blocked]" in out and "Read open issues (Trello)" in out
        assert "Nothing was proposed or saved" in out and "What to do:" in out
        assert "approve" not in json.dumps(slack.buttons())


def test_server_text_cannot_mention_or_link(slack: Slack) -> None:
    slack.stack.issues.create_issue("[ATLAS] <!channel> <https://evil.example|click>")
    slack.command("review ATLAS 2026-12-05")
    out = slack.text()
    assert "<!channel>" not in out and "&lt;!channel&gt;" in out


def test_ask_the_agent_and_approve_its_proposal(stack: Any) -> None:
    slack = Slack(stack, [[ModelTurn(tool_calls=[ToolCall("c1", "prepare_project_review",
                                                          {"project_key": "ATLAS", "review_date": "2026-12-05"})]),
                           ModelTurn(text="I prepared the ATLAS review.")]])
    slack.command("ask prepare my Friday review for ATLAS")

    buttons = slack.buttons()
    out = slack.text()
    assert "Prepare the review document" in out and "I prepared the ATLAS review." in out
    slack.click(buttons["approve"])
    assert REVIEW_PATH in stack.storage.files


def test_agent_question_and_answer(stack: Any) -> None:
    slack = Slack(stack, [
        [ModelTurn(tool_calls=[ToolCall("c1", "ask_user", {"question": "ATLAS or BOREALIS?"})])],
        [ModelTurn(text="BOREALIS has 1 note.")],
    ])
    slack.command("ask is my review ready?")
    out = slack.text()
    assert "ATLAS or BOREALIS?" in out and "/docagent answer run_" in out
    run_id = out.split("/docagent answer ")[1].split(" ")[0]

    slack.command(f"answer {run_id} BOREALIS")
    assert "BOREALIS has 1 note." in slack.text()


def test_bad_trello_list_id(slack: Slack) -> None:
    slack.command("review ATLAS 2026-12-05 --list nope")
    assert "24 characters" in slack.text()


def test_without_dev_sign_in_the_api_decides_who_the_user_is(stack: Any) -> None:
    """Real mode: the bot forwards Slack's signed request; an unlinked user gets a sign-in link."""
    seen: list[httpx.Request] = []

    def api(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(403, json={"error": {"code": "slack_not_linked", "message": "Sign in",
                                                   "sign_in_url": "https://reviews.example/v1/auth/slack/start"}})

    posted: list[dict[str, Any]] = []
    config = BotConfig("https://reviews.example", "https://reviews.example/agent", SIGNING, "s" * 40)
    bot = Bot(config, transport=httpx.MockTransport(api), post=lambda url, body: posted.append(body))
    client = TestClient(create_app(config, bot))
    from conftest import sign

    body = b"command=%2Fdocagent&text=readiness+ATLAS&team_id=T1&user_id=U_NEW&response_url=x"
    ts = str(int(time.time()))
    client.post("/slack/commands", content=body, headers={
        "Content-Type": "application/x-www-form-urlencoded", "X-Slack-Request-Timestamp": ts,
        "X-Slack-Signature": sign(body, ts)})

    exchange = seen[0]
    assert exchange.url.path == "/v1/auth/slack/bot-token"
    assert exchange.content == body  # forwarded unchanged, so the API can verify the same bytes
    assert exchange.headers["X-Slack-Signature"] == sign(body, ts)
    assert exchange.headers["X-Bot-Secret"] == "s" * 40
    assert "Sign in first" in json.dumps(posted)


def test_posts_only_go_to_slack() -> None:
    sent: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        return httpx.Response(200)

    bot = Bot(BotConfig("http://127.0.0.1:8000", "http://127.0.0.1:8001", SIGNING, "x" * 40),
              transport=httpx.MockTransport(record))
    bot.post("https://evil.example/steal", {"text": "x"})
    bot.post("https://hooks.slack.com/commands/1/2/3", {"text": "x"})
    assert sent == ["https://hooks.slack.com/commands/1/2/3"]


# --- approving only what was shown (Shini's review) -----------------------------------


def long_proposal(characters: int) -> dict[str, Any]:
    content = "".join(f"line {i:05d} " + "x" * 60 + "\n" for i in range(characters // 71 + 1))[:characters]
    return {"proposal_id": "pr_1", "version": 1, "proposal_hash": "h" * 64, "expires_at": "soon",
            "payload": {"actions": [{"type": "storage.create", "path": "/projects/A/reviews/x.md",
                                     "content": content}]}}


def shown_text(message: dict[str, Any]) -> str:
    return "".join(b["text"]["text"] for b in message["blocks"] if b["type"] == "section")


def test_a_long_document_is_shown_in_full_before_approve() -> None:
    from docbot.blocks import proposal_message

    proposal = long_proposal(20_000)
    message = proposal_message(proposal)

    content = proposal["payload"]["actions"][0]["content"]
    assert content.replace("\n", "") in shown_text(message).replace("```", "").replace("\n", "")
    assert all(len(b["text"]["text"]) <= 3000 for b in message["blocks"] if b["type"] == "section")
    assert len(message["blocks"]) <= 50
    assert any(e["action_id"] == "approve" for b in message["blocks"] if b["type"] == "actions" for e in b["elements"])


def test_a_document_too_long_for_slack_cannot_be_approved_there() -> None:
    from docbot.blocks import proposal_message

    message = proposal_message(long_proposal(200_000))

    buttons = [e["action_id"] for b in message["blocks"] if b["type"] == "actions" for e in b["elements"]]
    assert buttons == ["reject"]
    assert "documentagent approve pr_1" in shown_text(message)
    assert len(message["blocks"]) <= 50


# --- Yashwanth's review: addresses and privacy -----------------------------------------


GATEWAY = "https://reviews-lab.example"


def test_token_exchange_on_loopback_then_workflow_through_the_https_gateway() -> None:
    from conftest import sign

    seen: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/auth/slack/bot-token":
            return httpx.Response(200, json={"access_token": "sfcli_" + "t" * 43, "token_type": "Bearer",
                                             "expires_in": 300, "user_id": "u1"})
        return httpx.Response(201, json={"workflow_id": "wf_1", "scenario": "review_readiness", "status": "completed",
                                         "steps": [], "result": {"project_key": "ATLAS", "missing": [], "unknown": []}})

    config = BotConfig(GATEWAY, GATEWAY + "/agent", SIGNING, "s" * 40, token_url="http://127.0.0.1:8000")
    config.check()
    posted: list[dict[str, Any]] = []
    bot = Bot(config, transport=httpx.MockTransport(server), post=lambda url, body: posted.append(body))
    client = TestClient(create_app(config, bot))
    body = b"command=%2Fdocagent&text=readiness+ATLAS&team_id=T1&user_id=U1&response_url=x"
    ts = str(int(time.time()))
    client.post("/slack/commands", content=body, headers={
        "Content-Type": "application/x-www-form-urlencoded", "X-Slack-Request-Timestamp": ts,
        "X-Slack-Signature": sign(body, ts)})

    exchange, workflow = seen
    assert str(exchange.url) == "http://127.0.0.1:8000/v1/auth/slack/bot-token"
    assert str(workflow.url) == GATEWAY + "/v1/workflows"
    assert workflow.headers["Authorization"] == "Bearer sfcli_" + "t" * 43
    assert "X-Bot-Secret" not in workflow.headers  # the bot's own secret only goes to the exchange


def test_outside_the_local_demo_the_api_and_agent_must_be_the_https_gateway() -> None:
    import pytest

    ok = BotConfig(GATEWAY, GATEWAY + "/agent", SIGNING, "s" * 40, token_url="http://127.0.0.1:8000")
    ok.check()
    for bad in (
        BotConfig("http://127.0.0.1:8000", GATEWAY + "/agent", SIGNING, "s" * 40),  # API not through the gateway
        BotConfig(GATEWAY, "http://127.0.0.1:8001", SIGNING, "s" * 40),  # agent not through the gateway
        BotConfig(GATEWAY, GATEWAY + "/agent", SIGNING, "s" * 40, token_url="http://10.0.0.5:8000"),  # plain HTTP off-box
    ):
        with pytest.raises(ValueError):
            bad.check()


def test_the_containerized_bot_may_exchange_tokens_only_at_the_exact_internal_api_address() -> None:
    import pytest

    internal = BotConfig(GATEWAY, GATEWAY + "/agent", SIGNING, "s" * 40, token_url="http://execution-api:8000")
    internal.check()
    assert internal.exchange_url == "http://execution-api:8000"
    # The calls made as the user still go through the HTTPS gateway.
    assert internal.api_url == GATEWAY and internal.agent_url == GATEWAY + "/agent"

    for token_url in (
        "http://execution-api:8001",  # another port
        "http://execution-api",  # no port
        "http://execution-api:8000/v1",  # a path
        "http://user:pw@execution-api:8000",  # credentials in the address
        "http://execution-api.evil.example:8000",  # a look-alike host
        "http://execution-agent:8000",  # another internal service
        "http://EXECUTION-API:8000",  # not the exact spelling
    ):
        with pytest.raises(ValueError):
            BotConfig(GATEWAY, GATEWAY + "/agent", SIGNING, "s" * 40, token_url=token_url).check()

    # The internal address is only for the token exchange, never for the API or the agent.
    for api, agent in (("http://execution-api:8000", GATEWAY + "/agent"), (GATEWAY, "http://execution-api:8000")):
        with pytest.raises(ValueError):
            BotConfig(api, agent, SIGNING, "s" * 40, token_url="http://execution-api:8000").check()


def test_every_reply_is_private_to_the_person_who_asked(slack: Slack) -> None:
    slack.command("help")
    slack.command("readiness ATLAS")
    slack.command("review ATLAS 2026-12-05")
    approve = slack.buttons()["approve"]
    slack.click(approve)
    slack.command("review ATLAS 2026-12-05 --list nope")

    assert len(slack.posted) >= 5
    assert {m["response_type"] for m in slack.posted} == {"ephemeral"}
    assert all("in_channel" not in json.dumps(m) for m in slack.posted)


def test_a_non_ascii_signature_or_timestamp_is_refused_not_a_crash(slack: Slack) -> None:
    # Found by fuzzing (docs/evidence/fuzzing/README.md): these public endpoints answered 500. "²" passes
    # isdigit() but not int(), and hmac.compare_digest refuses non-ASCII text.
    body = b"command=%2Fdocagent&text=help&team_id=T1&user_id=U_LAYA"
    now = str(int(time.time())).encode()
    client = TestClient(slack.client.app, raise_server_exceptions=False)
    for path in ("/slack/commands", "/slack/interactions"):
        # b"\xb2" is "²" once the server decodes the header as Latin-1.
        for timestamp, signature in ((now, b"v0=\x80"), (b"\xb2", b"v0=" + b"0" * 64)):
            response = client.post(path, content=body, headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": timestamp, "X-Slack-Signature": signature,
            })
            assert response.status_code == 401, (path, timestamp, signature)
    assert slack.posted == []
