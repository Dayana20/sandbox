"""Which API routes the Nginx gateway lets through without a login.

Plain data, so the gateway tests can run without the app's dependencies.
`tests/test_gateway_routes.py` fails when the app has a route that is not
listed here, so adding a route means deciding, on purpose, whether it is
public. The Nginx config itself does the opposite: a route it does not know
needs a login (infra/nginx/document-storage.conf).
"""

# Exactly these requests are answered without a login.
PUBLIC_ROUTES = {
    ("GET", "/"),
    ("GET", "/health"),
    ("GET", "/docs"),
    ("GET", "/openapi.json"),
}

# Everything else needs the gateway login.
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
    # Calendar, issue tracker and storage in one request
    ("POST", "/workflows/meeting"),
    # Project Review workflows and approvals (C1, C5); also require sign-in
    ("POST", "/v1/workflows"),
    ("GET", "/v1/workflows/{workflow_id}"),
    ("POST", "/v1/workflows/{workflow_id}/cancel"),
    ("GET", "/v1/proposals/{proposal_id}"),
    ("POST", "/v1/proposals/{proposal_id}/decision"),
    # Which user the caller's token belongs to; used by the agent service
    ("GET", "/v1/whoami"),
    ("GET", "/v1/projects"),
    # Counts and timings for operators (docs/OBSERVABILITY.md). Read on the
    # VM's loopback port; through the gateway it needs the login.
    ("GET", "/metrics"),
    # Documentation pages that are not on the public list.
    # /docs/oauth2-redirect is not served: the docs page is ours and the API
    # has no OAuth. HEAD / and HEAD /health are public too, in the Nginx
    # config; this walk skips HEAD, so they are not listed here.
    ("GET", "/redoc"),
}
