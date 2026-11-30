"""
    What the API's middleware records for each request, and the /metrics body.

    Requests are split into three kinds so a fast health check cannot hide a
    slow product endpoint in one average:
      health   - liveness, the root page and the docs: no database, no provider
      provider - calls Dropbox, the calendar or the issue tracker (or may, on approval)
      ordinary - everything else: reading workflow and proposal state, whoami
"""

import time

from app.observability import catalog, controls
from app.observability.events import process_stats, release

_STARTED = time.time()

HEALTH_ROUTES = {"/", "/health", "/docs", "/openapi.json", "/redoc", "/metrics"}
PROVIDER_ROUTES = {
    ("POST", "/v1/workflows"),
    ("POST", "/v1/proposals/{proposal_id}/decision"),
    ("POST", "/workflows/meeting"),
    ("GET", "/health/provider"),
    ("GET", "/health/storage"),
}


def route_kind(method: str, route: str) -> str:
    if route in HEALTH_ROUTES:
        return "health"
    if (method, route) in PROVIDER_ROUTES or route.startswith("/files"):
        return "provider"
    return "ordinary"


def status_class(status: int) -> str:
    return f"{status // 100}xx"


def record_request(method: str, route: str, status: int, seconds: float) -> None:
    kind = route_kind(method, route)
    catalog.API_REQUESTS.inc(route=route, method=method, kind=kind, status_class=status_class(status))
    catalog.API_DURATION.observe(seconds, route=route, method=method, kind=kind)


def refresh_process_gauges(service: str) -> None:
    catalog.BUILD_INFO.set(1, service=service, release=release())
    catalog.PROCESS_START.set(_STARTED, service=service)
    stats = process_stats()
    catalog.PROCESS_RSS.set(stats.get("rss_bytes", stats["peak_rss_bytes"]), service=service)
    catalog.PROCESS_CPU.set(stats["cpu_seconds"], service=service)
    if service == "api":
        catalog.WRITES_PAUSED.set(1 if controls.writes_paused() else 0, service=service)
    else:
        catalog.AGENT_PAUSED.set(1 if controls.agent_paused() else 0, service=service)


def metrics_text(service: str) -> str:
    refresh_process_gauges(service)
    return catalog.REGISTRY.render()
