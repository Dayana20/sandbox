"""Which routes the Nginx gateway lets through without its Basic login, and why.

Plain data, so the gateway tests can run without the app's dependencies.
`tests/test_gateway_routes.py` fails when the application, in production
session mode with every sign-in route and the Milestone 1 routes mounted
(`LEGACY_SHARED_ROUTES=1`), has a route that is not listed
here, so adding a route means deciding, on purpose, who authenticates it. The
Nginx config itself does the opposite: a route it does not know needs the
gateway login (infra/nginx/document-storage.conf).

Three kinds of route:

- PUBLIC_ROUTES: answered to anyone; they hold nothing secret.
- APP_AUTH_ROUTES: the gateway does not ask for its login because the
  application signs the caller in itself (session cookie plus CSRF token, or a
  Bearer token). These are the routes the API refuses without a credential.
- PROTECTED_ROUTES: the gateway's Basic login is the only protection. The API
  has no caller authentication on them.

Paths are the application's route templates. `{name}` stands for one id.
"""

# Exactly these requests are answered without any login.
PUBLIC_ROUTES = {
    ("GET", "/"),
    ("GET", "/health"),
    ("GET", "/docs"),
    ("GET", "/openapi.json"),
}

# The API signs the caller in. The gateway's login is switched off for these,
# and the API answers 401 (no usable credential) or 403 (no CSRF token, or not
# the production HTTPS origin) by itself.
APP_AUTH_ROUTES = {
    # Slack sign-in, session identity and logout
    ("GET", "/v1/auth/slack/start"),
    ("GET", "/v1/auth/slack/callback"),
    ("GET", "/v1/me"),
    ("GET", "/v1/whoami"),
    ("POST", "/v1/auth/logout"),
    # Terminal client sign-in and its credentials
    ("GET", "/v1/projects"),
    ("GET", "/v1/auth/cli"),
    ("GET", "/v1/auth/cli/authorize"),
    ("GET", "/v1/auth/cli/consent"),
    ("POST", "/v1/auth/cli/approve"),
    ("POST", "/v1/auth/cli/token"),
    ("POST", "/v1/auth/cli/revoke"),
    ("POST", "/v1/auth/cli/credentials"),
    ("POST", "/v1/auth/cli/logout"),
    ("POST", "/v1/auth/cli/revoke-other-devices"),
    # Provider connections (mounted only when that provider's flag is on)
    ("GET", "/v1/connections"),                   # the Connect buttons page
    ("GET", "/v1/trello-picker"),
    ("GET", "/v1/connections/trello/lists"),
    ("GET", "/v1/connections/dropbox"),
    ("GET", "/v1/connections/trello"),
    ("GET", "/v1/connections/calendar"),
    ("POST", "/v1/connections/dropbox/start"),
    ("POST", "/v1/connections/trello/start"),
    ("POST", "/v1/connections/calendar/start"),
    ("POST", "/v1/connections/dropbox/disconnect"),
    ("POST", "/v1/connections/trello/disconnect"),
    ("POST", "/v1/connections/calendar/disconnect"),
    ("GET", "/v1/auth/dropbox/callback"),
    ("GET", "/v1/auth/trello/callback"),
    ("GET", "/v1/auth/calendar/callback"),
    # Workflows and proposals (C1, C5)
    ("POST", "/v1/workflows"),
    ("GET", "/v1/workflows/{workflow_id}"),
    ("POST", "/v1/workflows/{workflow_id}/cancel"),
    ("GET", "/v1/proposals/{proposal_id}"),
    ("POST", "/v1/proposals/{proposal_id}/decision"),
}

# Of those, where the caller's own Bearer token is forwarded to the API
# (the terminal client). Everywhere else the Authorization header is dropped.
BEARER_ROUTES = {
    ("GET", "/v1/whoami"),
    ("GET", "/v1/projects"),
    ("GET", "/v1/connections/trello/lists"),     # the terminal client's Trello list picker
    ("POST", "/v1/workflows"),
    ("GET", "/v1/workflows/{workflow_id}"),
    ("POST", "/v1/workflows/{workflow_id}/cancel"),
    ("GET", "/v1/proposals/{proposal_id}"),
    ("POST", "/v1/proposals/{proposal_id}/decision"),
    ("POST", "/v1/auth/cli/logout"),
}

# Everything else needs the gateway login.
# Never reachable through the gateway, with or without its login: both 443 servers answer
# 404 before checking the login (infra/nginx/document-storage.conf). The Slack bot
# exchanges Slack's signed request for a 5-minute token here on its own internal
# network (compose.slack.yaml), where the API lets its address reach nothing else.
GATEWAY_BLOCKED_ROUTES = {
    ("POST", "/v1/auth/slack/bot-token"),
}

PROTECTED_ROUTES = {
    # Storage
    ("POST", "/files"),
    ("GET", "/files"),
    ("PUT", "/files"),
    ("PATCH", "/files"),
    ("DELETE", "/files"),
    ("GET", "/files/metadata"),
    ("GET", "/files/download"),
    # Calls Dropbox, so it is not a plain liveness check
    ("GET", "/health/provider"),
    ("GET", "/health/storage"),
    # Database and schema readiness; releases and alerts read it on loopback
    ("GET", "/health/ready"),
    # Calendar, issue tracker and storage in one request (legacy, no user)
    ("POST", "/workflows/meeting"),
    # Counts and timings for operators (docs/OBSERVABILITY.md). Read on the
    # VM's loopback port; through the gateway it needs the login.
    ("GET", "/metrics"),
    # Documentation pages that are not on the public list.
    # /docs/oauth2-redirect is not served: the docs page is ours and the API
    # has no OAuth. HEAD / and HEAD /health are public too, in the Nginx
    # config; this walk skips HEAD, so they are not listed here.
    ("GET", "/redoc"),
}

# The agent service (services/agent/app.py), reached through the gateway as
# /agent/<its path>. The five run routes are signed in by the agent and the API
# (the agent forwards the caller's credential and asks the API who it is); the
# rest keep the gateway login.
AGENT_APP_AUTH_ROUTES = {
    ("POST", "/agent/v1/agent/runs"),
    ("GET", "/agent/v1/agent/runs/{run_id}"),
    ("POST", "/agent/v1/agent/runs/cancel"),
    ("POST", "/agent/v1/agent/runs/{run_id}/cancel"),
    ("POST", "/agent/v1/agent/runs/{run_id}/messages"),
}
AGENT_BEARER_ROUTES = set(AGENT_APP_AUTH_ROUTES)
AGENT_PROTECTED_ROUTES = {
    ("GET", "/agent/health"),
    ("GET", "/agent/health/ready"),
    ("GET", "/agent/metrics"),
    # FastAPI's own pages on the agent; not part of its contract, so not signed-in routes
    ("GET", "/agent/docs"),
    ("GET", "/agent/docs/oauth2-redirect"),
    ("GET", "/agent/openapi.json"),
    ("GET", "/agent/redoc"),
}

ALL_APP_AUTH_ROUTES = APP_AUTH_ROUTES | AGENT_APP_AUTH_ROUTES
ALL_BEARER_ROUTES = BEARER_ROUTES | AGENT_BEARER_ROUTES
ALL_PROTECTED_ROUTES = PROTECTED_ROUTES | AGENT_PROTECTED_ROUTES


def concrete(path: str) -> str:
    """A request path for a route template: every `{name}` becomes a plausible id."""
    out, rest = [], path
    while "{" in rest:
        head, _, tail = rest.partition("{")
        _, _, rest = tail.partition("}")
        out.append(head + "abc_123")
    out.append(rest)
    return "".join(out)
