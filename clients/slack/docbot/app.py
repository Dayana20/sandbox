"""The Slack bot: a second interface to the same workflows as the CLI.

    POST /slack/commands       the /docagent slash command
    POST /slack/interactions   Approve / Reject button clicks
    GET  /health

For every request the bot:
1. checks Slack's signature and timestamp itself (cheap rejection),
2. answers Slack within 3 seconds ("On it..."),
3. then, in the background, forwards Slack's original signed request to the
   API (POST /v1/auth/slack/bot-token), which verifies it again and returns a
   5-minute credential for exactly that Slack user,
4. calls the API and agent as that user, like the CLI does, and posts the
   result to the request's response_url.

The bot never decides who the user is and keeps no credentials between requests.
It calls only the API and the agent, never a provider or the database.
"""

import hashlib
import hmac
import json
import re
import shlex
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse, Response

from docbot import blocks
from docbot.config import BotConfig
from documentagent.agent_client import RUN_TIMEOUT_SECONDS, AgentClient
from documentagent.api_client import ApiClient
from documentagent.errors import ApiError
from documentagent.http import HttpService

Post = Callable[[str, dict[str, Any]], None]
MAX_AGE_SECONDS = 5 * 60
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
TRELLO_LIST_ID = re.compile(r"[0-9a-f]{24}")


def take_list_option(args: list[str]) -> tuple[list[str], str | None | bool]:
    """Pull "--list <id>" out of the words. False means it was given but isn't a Trello list ID."""
    if "--list" not in args:
        return args, None
    at = args.index("--list")
    value = args[at + 1].lower() if at + 1 < len(args) else ""
    rest = args[:at] + args[at + 2:]
    return (rest, value) if TRELLO_LIST_ID.fullmatch(value) else (rest, False)


class SignedRequest:
    """Slack's request exactly as received, so the API can verify the same bytes."""

    def __init__(self, body: bytes, headers: dict[str, str]) -> None:
        self.body = body
        self.timestamp = headers.get("x-slack-request-timestamp", "")
        self.signature = headers.get("x-slack-signature", "")
        self.content_type = headers.get("content-type", "application/x-www-form-urlencoded")

    def valid(self, signing_secret: str, now: float) -> bool:
        # Same check as the API (app/auth/slack_bot.py), repeated so junk never reaches it. ASCII only (found by
        # fuzzing): "²" passes isdigit() but not int(), and compare_digest refuses non-ASCII text; both were a 500.
        if not (self.timestamp.isascii() and self.timestamp.isdigit()) or not self.signature.isascii():
            return False
        if abs(now - int(self.timestamp)) > MAX_AGE_SECONDS:
            return False
        base = b"v0:" + self.timestamp.encode() + b":" + self.body
        expected = "v0=" + hmac.new(signing_secret.encode(), base, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, self.signature)

    def form(self) -> dict[str, str]:
        return {k: v[0] for k, v in parse_qs(self.body.decode("utf-8")).items()}


class NotLinked(Exception):
    def __init__(self, sign_in_url: str) -> None:
        super().__init__(sign_in_url)
        self.sign_in_url = sign_in_url


class Bot:
    def __init__(
        self,
        config: BotConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        post: Post | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self.transport = transport
        self.clock = clock
        self._http = httpx.Client(transport=transport, timeout=30.0)
        self.post = post or self._post

    def _post(self, url: str, body: dict[str, Any]) -> None:
        if not url.startswith("https://hooks.slack.com/"):  # never post anywhere but Slack
            return
        self._http.post(url, json=body)

    # --- who is this? -----------------------------------------------------------

    def credential_for(self, request: SignedRequest, slack_user_id: str) -> str:
        """A short-lived credential for the Slack user, decided by the API."""
        if self.config.dev_sign_in:  # local stack only (checked in BotConfig)
            return "dev:" + slack_user_id.lower()
        try:
            response = self._http.post(
                f"{self.config.exchange_url}/v1/auth/slack/bot-token",
                content=request.body,
                headers={
                    "Content-Type": request.content_type,
                    "X-Slack-Request-Timestamp": request.timestamp,
                    "X-Slack-Signature": request.signature,
                    "X-Bot-Secret": self.config.bot_api_secret,
                },
            )
        except httpx.TransportError:
            raise ApiError(None, "connection_failed", f"Could not connect to {self.config.exchange_url}.") from None
        body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
        if response.is_success:
            return str(body["access_token"])
        error = body.get("error") if isinstance(body, dict) else None
        error = error if isinstance(error, dict) else {}
        if error.get("code") == "slack_not_linked":
            raise NotLinked(str(error.get("sign_in_url", "")))
        raise ApiError(response.status_code, str(error.get("code", "unauthenticated")), str(error.get("message", "")))

    def clients(self, token: str) -> tuple[ApiClient, AgentClient]:
        def source() -> str:
            return token

        api = ApiClient(HttpService(self.config.api_url, token=source, transport=self.transport))
        agent = AgentClient(HttpService(self.config.agent_url, token=source, transport=self.transport,
                                        timeout=RUN_TIMEOUT_SECONDS))
        return api, agent

    # --- /docagent ----------------------------------------------------------------

    def run_command(self, request: SignedRequest) -> None:
        form = request.form()
        response_url = form.get("response_url", "")
        try:
            words = shlex.split(form.get("text", ""))
        except ValueError:
            words = []
        if not words or words[0] == "help":
            self.post(response_url, blocks.HELP)
            return
        try:
            token = self.credential_for(request, form.get("user_id", ""))
            api, agent = self.clients(token)
            self.post(response_url, self.dispatch(words, api, agent, request, lambda m: self.post(response_url, m)))
        except NotLinked as exc:
            self.post(response_url, blocks.not_linked_message(exc.sign_in_url))
        except ApiError as error:
            self.post(response_url, blocks.error_message(error))

    def dispatch(self, words: list[str], api: ApiClient, agent: AgentClient, request: SignedRequest,
                 say: Callable[[blocks.Message], None]) -> blocks.Message:
        """Runs one /docagent command as the user. `say` posts an earlier message (the steps)."""
        name, args = words[0].lower(), words[1:]
        args, trello = take_list_option(args)
        if trello is False:
            return blocks.message([blocks.section("`--list` needs a full Trello list ID (24 characters, 0-9 a-f).")],
                                  "Bad list ID", public=False)
        extra = {"trello_list_id": trello} if trello else {}
        key = f"slack:{request.signature[-40:]}"  # the same Slack request never starts two workflows

        if name == "readiness" and len(args) == 1:
            project = args[0].upper()
            workflow = api.start_workflow("review_readiness", {"project_key": project, **extra}, key)
            return blocks.workflow_message(workflow, f"Checking what's missing for the {project} review")

        if name == "review" and len(args) in (2, 4) and DATE.fullmatch(args[1]):
            project, day = args[0].upper(), args[1]
            inputs: dict[str, Any] = {"project_key": project, "review_date": day, **extra}
            if len(args) == 4:
                inputs["schedule_meeting"] = {"start": args[2], "end": args[3]}
            workflow = api.start_workflow("prepare_project_review", inputs, key)
            title = f"Preparing the {project} review for {day}"
            if workflow.get("status") == "awaiting_approval" and workflow.get("proposal_id"):
                say(blocks.message([blocks.section(f"*{blocks.esc(title)}* _(fixed workflow, no AI)_"),
                                    blocks.section(blocks.step_lines(workflow.get("steps") or []))], title))
                return blocks.proposal_message(api.get_proposal(str(workflow["proposal_id"])))
            return blocks.workflow_message(workflow, title)

        if name == "ask" and args:
            run = agent.start_run(" ".join(args), key)
            return self.after_run(run, api, say)

        if name == "answer" and len(args) >= 2 and args[0].startswith("run_"):
            run = agent.answer(args[0], " ".join(args[1:]))
            return self.after_run(run, api, say)

        return blocks.HELP

    def after_run(self, run: dict[str, Any], api: ApiClient, say: Callable[[blocks.Message], None]) -> blocks.Message:
        if run.get("status") == "awaiting_approval" and run.get("proposal_id"):
            say(blocks.run_message(run))  # the agent's steps and answer first, then the full proposal
            return blocks.proposal_message(api.get_proposal(str(run["proposal_id"])))
        return blocks.run_message(run)

    # --- Approve / Reject ----------------------------------------------------------------

    def run_interaction(self, request: SignedRequest) -> None:
        payload = json.loads(request.form().get("payload", "{}"))
        response_url = str(payload.get("response_url", ""))
        user = payload.get("user") or {}
        action = (payload.get("actions") or [{}])[0]
        decision = {"approve": "approve", "reject": "reject"}.get(str(action.get("action_id")))
        if decision is None:
            return
        try:
            choice = json.loads(action.get("value") or "{}")
            token = self.credential_for(request, str(user.get("id", "")))
            api, _ = self.clients(token)
            # The API checks that this version and hash are still the current proposal.
            result = api.decide(str(choice["id"]), decision, int(choice["v"]), str(choice["h"]))
            self.post(response_url, blocks.outcome_message(result, str(user.get("name") or user.get("id"))))
        except NotLinked as exc:
            self.post(response_url, blocks.not_linked_message(exc.sign_in_url))
        except ApiError as error:
            self.post(response_url, blocks.error_message(error))
        except (KeyError, TypeError, ValueError):
            self.post(response_url, blocks.error_message(ApiError(400, "invalid_request", "That button is broken.")))


def create_app(config: BotConfig | None = None, bot: Bot | None = None) -> FastAPI:
    config = config or BotConfig.from_env()
    bot = bot or Bot(config)
    app = FastAPI(title="DocumentAgent Slack bot", docs_url=None, redoc_url=None, openapi_url=None)

    async def signed(request: Request) -> SignedRequest | None:
        incoming = SignedRequest(await request.body(), {k.lower(): v for k, v in request.headers.items()})
        return incoming if incoming.valid(config.signing_secret, bot.clock()) else None

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/slack/commands")
    async def commands(request: Request, background: BackgroundTasks) -> Response:
        incoming = await signed(request)
        if incoming is None:
            return Response(status_code=401)
        background.add_task(bot.run_command, incoming)
        return JSONResponse({"response_type": "ephemeral", "text": "🦉 On it..."})

    @app.post("/slack/interactions")
    async def interactions(request: Request, background: BackgroundTasks) -> Response:
        incoming = await signed(request)
        if incoming is None:
            return Response(status_code=401)
        background.add_task(bot.run_interaction, incoming)
        return Response(status_code=200)

    return app
