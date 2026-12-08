"""Where the CLI finds the team's services.

By default the CLI talks to the deployed product, so a user only installs it and runs it.
`--local` (or the URL flags and env vars) points it at the services on your own computer.

Order: a flag, then the env var, then the default. When only the API URL is given, the agent
is found next to it: `<api>/agent` behind a gateway, as on the deployed product, or port 8001
for the local stack.
"""

import os
from dataclasses import dataclass

PRODUCTION_API_URL = "https://syncflow.duckdns.org"
PRODUCTION_AGENT_URL = PRODUCTION_API_URL + "/agent"
LOCAL_API_URL = "http://127.0.0.1:8000"
LOCAL_AGENT_URL = "http://127.0.0.1:8001"


def agent_next_to(api_url: str) -> str:
    """The agent URL that goes with an API URL when only the API URL was given."""
    if api_url == LOCAL_API_URL:
        return LOCAL_AGENT_URL
    return api_url + "/agent"


@dataclass(frozen=True)
class Config:
    api_url: str
    agent_url: str

    @property
    def is_production(self) -> bool:
        return self.api_url == PRODUCTION_API_URL

    @classmethod
    def from_env(
        cls, api_url: str | None = None, agent_url: str | None = None, *, local: bool = False
    ) -> "Config":
        api = (api_url or os.environ.get("DOCUMENTAGENT_API_URL") or "").rstrip("/")
        agent = (agent_url or os.environ.get("DOCUMENTAGENT_AGENT_URL") or "").rstrip("/")
        if not api:
            api = LOCAL_API_URL if local else PRODUCTION_API_URL
        if not agent:
            agent = agent_next_to(api)
        return cls(api_url=api, agent_url=agent)
