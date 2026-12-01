"""Where the CLI finds the team's services. Values come from flags or env vars."""

import os
from dataclasses import dataclass

DEFAULT_API_URL = "http://127.0.0.1:8000"
DEFAULT_AGENT_URL = "http://127.0.0.1:8001"


@dataclass(frozen=True)
class Config:
    api_url: str
    agent_url: str

    @classmethod
    def from_env(cls, api_url: str | None = None, agent_url: str | None = None) -> "Config":
        return cls(
            api_url=(api_url or os.environ.get("DOCUMENTAGENT_API_URL") or DEFAULT_API_URL).rstrip("/"),
            agent_url=(agent_url or os.environ.get("DOCUMENTAGENT_AGENT_URL") or DEFAULT_AGENT_URL).rstrip("/"),
        )
