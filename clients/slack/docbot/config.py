"""Settings for the Slack bot, from the environment. Secrets never have defaults."""

import os
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class BotConfig:
    api_url: str  # the execution API, reached directly on the server (not through the gateway)
    agent_url: str
    signing_secret: str  # Slack app's signing secret: the bot checks every request too
    bot_api_secret: str  # the bot's own credential for POST /v1/auth/slack/bot-token
    dev_sign_in: bool = False  # local stack only: Slack user U123 acts as "dev:u123"

    @classmethod
    def from_env(cls) -> "BotConfig":
        config = cls(
            api_url=os.environ.get("DOCBOT_API_URL", "http://127.0.0.1:8000").rstrip("/"),
            agent_url=os.environ.get("DOCBOT_AGENT_URL", "http://127.0.0.1:8001").rstrip("/"),
            signing_secret=os.environ["SLACK_SIGNING_SECRET"],
            bot_api_secret=os.environ.get("SLACK_BOT_API_SECRET", ""),
            dev_sign_in=os.environ.get("DOCBOT_DEV_SIGN_IN") == "1",
        )
        config.check()
        return config

    def check(self) -> None:
        if len(self.signing_secret) < 16:
            raise ValueError("SLACK_SIGNING_SECRET is missing or too short")
        if self.dev_sign_in:
            if urlsplit(self.api_url).hostname not in {"127.0.0.1", "localhost"}:
                raise ValueError("DOCBOT_DEV_SIGN_IN is only for a local API")
        elif len(self.bot_api_secret) < 32:
            raise ValueError("SLACK_BOT_API_SECRET must be at least 32 characters")
