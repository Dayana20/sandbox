"""
    How many agent runs may work at once.

    There is no queue: a run request that finds every slot taken is refused at
    once with 429 and Retry-After, before any model or API call. A queue would
    hide overload behind growing waits on a 1 GB VM; a fast refusal keeps the
    runs already accepted inside their 60 second limit, and the client can
    retry with the same client_request_id without risk of a duplicate run.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from app.observability import catalog


class Overloaded(Exception):
    pass


class Admission:
    def __init__(self, limit: int):
        if limit <= 0:
            raise ValueError("the limit must be positive")
        self.limit = limit
        self._slots = threading.BoundedSemaphore(limit)
        catalog.AGENT_LIMIT.set(limit, service="agent")
        catalog.AGENT_ACTIVE.set(0, service="agent")

    @contextmanager
    def slot(self) -> Iterator[None]:
        if not self._slots.acquire(blocking=False):
            catalog.AGENT_REJECTED.inc(reason="overloaded")
            raise Overloaded()
        catalog.AGENT_ACTIVE.add(1, service="agent")
        try:
            yield
        finally:
            catalog.AGENT_ACTIVE.add(-1, service="agent")
            self._slots.release()
