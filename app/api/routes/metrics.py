"""
    GET /metrics: this process's counters in the Prometheus text format.

    Behind the gateway login like every route that is not on the public list
    (tests/gateway_routes.py). On the VM, read it on the loopback port
    instead: curl -s http://127.0.0.1:8000/metrics. It holds counts and
    timings only, never ids, paths or messages.
"""

from fastapi import APIRouter
from starlette.responses import Response

from app.observability.http import metrics_text
from app.observability.metrics import CONTENT_TYPE

router = APIRouter(tags=["operations"])


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    return Response(metrics_text("api"), media_type=CONTENT_TYPE)
