"""
    One JSON log line per lifecycle event, shared by the API and the agent.

    Only the fields in FIELDS are written, and each value is checked: ids must
    look like ids, words must come from a short plain vocabulary, numbers must
    be numbers. Anything else is dropped or replaced with "invalid", so a
    token, a path, a prompt or an error message cannot end up in the log by
    accident. Correlation ids live here, never in metric labels.
"""

import contextvars
import json
import logging
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any

_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_WORD = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
# Only a route template may contain slashes and braces.
_ROUTE = re.compile(r"^[A-Za-z0-9_./{}-]{1,120}$")

# field -> kind of value allowed
FIELDS: dict[str, str] = {
    "request_id": "id",
    "run_id": "id",
    "workflow_id": "id",
    "proposal_id": "id",
    "action_id": "id",
    "event": "word",
    "operation": "word",
    "outcome": "word",
    "error_code": "word",
    "route": "route",
    "method": "word",
    "provider": "word",
    "tool": "word",
    "model": "word",
    "entrypoint": "word",
    "status": "int",
    "duration_ms": "int",
    "steps": "int",
    "tool_calls": "int",
    "input_tokens": "int",
    "output_tokens": "int",
}


# The id of the request being handled, set by the service's middleware. A
# sync route runs in a worker thread that copies this context, so events and
# outgoing calls made while handling the request see it too.
current_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)

SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def request_id_from(supplied: str | None) -> str:
    """Keep a caller's id only if it looks like an id; otherwise make a new one."""
    if supplied and SAFE_REQUEST_ID.fullmatch(supplied):
        return supplied
    return uuid.uuid4().hex


def release() -> str:
    """The deployed version: RELEASE (set by the deploy to the commit), else "dev"."""
    value = os.getenv("RELEASE", "dev")
    return value if _ID.fullmatch(value) else "invalid"


def _check(kind: str, value: Any) -> Any:
    if value is None:
        return None
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return int(value)
    text = str(value)
    pattern = {"id": _ID, "route": _ROUTE}.get(kind, _WORD)
    return text if pattern.fullmatch(text) else "invalid"


def build(service: str, event: str, **fields: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "service": service,
        "release": release(),
        "event": _check("word", event),
    }
    if "request_id" not in fields and current_request_id.get():
        fields["request_id"] = current_request_id.get()
    for name, value in fields.items():
        kind = FIELDS.get(name)
        if kind is None:
            continue  # not on the list: never written
        checked = _check(kind, value)
        if checked is not None:
            record[name] = checked
    return record


_logger = logging.getLogger("app.events")
if not _logger.handlers:
    # Same arrangement as app.access: printed by its own handler, and still
    # propagated so tests can read it with caplog.
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _logger.addHandler(_handler)
_logger.setLevel(logging.INFO)


def emit(service: str, event: str, level: int = logging.INFO, **fields: Any) -> None:
    """Write the event. A logging failure never fails the request."""
    try:
        _logger.log(level, json.dumps(build(service, event, **fields), separators=(",", ":")))
    except Exception:  # telemetry must never break the user's request
        pass


class Stopwatch:
    """Monotonic timing, so a clock change never gives a negative duration."""

    def __init__(self) -> None:
        self.started = time.monotonic()

    def seconds(self) -> float:
        return time.monotonic() - self.started

    def ms(self) -> int:
        return int(self.seconds() * 1000)


def process_stats() -> dict[str, float]:
    """
        This process's peak memory and CPU time, from the OS. No extra library.

        The resource module exists only on Linux and macOS. On Windows the
        services still start; memory is reported as 0 and CPU time comes
        from the standard library.
    """
    try:
        import resource
    except ImportError:
        return {"peak_rss_bytes": 0.0, "cpu_seconds": time.process_time()}
    usage = resource.getrusage(resource.RUSAGE_SELF)
    # ru_maxrss is kilobytes on Linux and bytes on macOS.
    peak = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    stats = {"peak_rss_bytes": float(peak), "cpu_seconds": usage.ru_utime + usage.ru_stime}
    try:
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    stats["rss_bytes"] = float(line.split()[1]) * 1024
    except OSError:
        pass
    return stats
