"""
    Timing and outcome of each provider call a workflow makes.

    A write whose result could not be confirmed is "unknown", not "error":
    the engine reconciles it instead of retrying, and the dashboard must not
    count it as a clean failure either.
"""

from app.observability import catalog
from app.observability.events import Stopwatch

STEP_PROVIDERS = {"read_storage": "storage", "read_issues": "issues", "read_calendar": "calendar"}
ACTION_PROVIDERS = {"storage.create": "storage", "calendar.create": "calendar"}
WRITE_OUTCOMES = {"verified": "ok", "failed": "error", "unknown": "unknown"}


def record(provider: str, operation: str, outcome: str, watch: Stopwatch) -> None:
    catalog.PROVIDER_CALLS.inc(provider=provider, operation=operation, outcome=outcome)
    catalog.PROVIDER_DURATION.observe(watch.seconds(), provider=provider, operation=operation)


def record_read(step: str, ok: bool, watch: Stopwatch) -> None:
    record(STEP_PROVIDERS.get(step, "other"), "read", "ok" if ok else "error", watch)


def record_write(action: dict, watch: Stopwatch) -> None:
    record(ACTION_PROVIDERS.get(action.get("type", ""), "other"), "write",
           WRITE_OUTCOMES.get(action.get("status", ""), "error"), watch)
