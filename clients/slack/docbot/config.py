"""Settings for the Slack bot, from the environment. Secrets never have defaults.

Two kinds of address:
- DOCBOT_TOKEN_URL: where the bot exchanges Slack's signed request for a
  user token (POST /v1/auth/slack/bot-token). On the server's loopback port,
  or, in the containerized deployment, exactly http://execution-api:8000 (the
  API's name on the internal Docker network); never through the gateway.
- DOCBOT_API_URL and DOCBOT_AGENT_URL: where the bot then calls the API and
  the agent as that user. These must be the canonical HTTPS gateway (lab or
  production domain), because production checks that signed-in requests come
  through it.
"""

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# The API on the deployment's internal Docker network (compose.production.yaml).
# Only this exact address is allowed over plain HTTP besides loopback.
INTERNAL_TOKEN_URL = "http://execution-api:8000"


@dataclass(frozen=True)
class BotConfig:
    api_url: str  # canonical HTTPS gateway, e.g. https://syncflow.duckdns.org
    agent_url: str  # e.g. https://syncflow.duckdns.org/agent
    signing_secret: str  # Slack app's signing secret: the bot checks every request too
    bot_api_secret: str  # the bot's own credential for POST /v1/auth/slack/bot-token
    dev_sign_in: bool = False  # local stack only: Slack user U123 acts as "dev:u123"
    token_url: str = ""  # loopback address of the API for the token exchange; empty means api_url

    @property
    def exchange_url(self) -> str:
        return (self.token_url or self.api_url).rstrip("/")

    @classmethod
    def from_env(cls) -> "BotConfig":
        config = cls(
            api_url=os.environ.get("DOCBOT_API_URL", "http://127.0.0.1:8000").rstrip("/"),
            agent_url=os.environ.get("DOCBOT_AGENT_URL", "http://127.0.0.1:8001").rstrip("/"),
            signing_secret=os.environ["SLACK_SIGNING_SECRET"],
            bot_api_secret=os.environ.get("SLACK_BOT_API_SECRET", ""),
            dev_sign_in=os.environ.get("DOCBOT_DEV_SIGN_IN") == "1",
            token_url=os.environ.get("DOCBOT_TOKEN_URL", "http://127.0.0.1:8000").rstrip("/"),
        )
        config.check()
        return config

    def check(self) -> None:
        if len(self.signing_secret) < 16:
            raise ValueError("SLACK_SIGNING_SECRET is missing or too short")
        if self.dev_sign_in:
            if urlsplit(self.api_url).hostname not in LOOPBACK:
                raise ValueError("DOCBOT_DEV_SIGN_IN is only for a local API")
            return
        if len(self.bot_api_secret) < 32:
            raise ValueError("SLACK_BOT_API_SECRET must be at least 32 characters")
        for name, url in (("DOCBOT_API_URL", self.api_url), ("DOCBOT_AGENT_URL", self.agent_url)):
            if urlsplit(url).scheme != "https":
                raise ValueError(f"{name} must be the HTTPS gateway (lab or production domain), not {url}")
        if self.exchange_url == INTERNAL_TOKEN_URL:
            return
        token = urlsplit(self.exchange_url)
        if token.scheme != "https" and token.hostname not in LOOPBACK:
            raise ValueError(
                f"DOCBOT_TOKEN_URL must be the API's loopback address, {INTERNAL_TOKEN_URL} or HTTPS"
            )
