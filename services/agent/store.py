"""
    Where agent runs are kept. The service keeps nothing in process memory
    between requests: every run is saved after each message, so a restart or
    a second agent process continues it.

    Every lookup is by (run id, user id). Another user's run id behaves
    exactly like an id that does not exist.
"""

import copy
import functools
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, ParamSpec, Protocol, TypeVar

logger = logging.getLogger(__name__)

RUNNING = "running"
INTERRUPTED = "interrupted"
CANCELLED = "cancelled"


class StoreUnavailable(Exception):
    """The run store (the database) could not be reached. Answered as 503, never 500."""


def _aware(moment: datetime) -> datetime:
    # SQLite returns naive datetimes; every time here is UTC.
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


@dataclass
class StoredRun:
    id: str
    user_id: str
    status: str
    stop_reason: str
    messages: list[dict[str, Any]]
    trace: list[dict[str, Any]]
    proposal_id: str | None
    workflow_ids: list[str]
    tool_calls: int
    model: str
    prompt_version: str
    tool_version: str
    input_tokens: int
    output_tokens: int
    # Set by a cancel request while the run is working; the loop checks it.
    cancel_requested: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class RunStore(Protocol):
    def get(self, run_id: str, user_id: str) -> StoredRun | None: ...

    def save(self, run: StoredRun) -> bool: ...

    def interrupt_if_stale(self, run_id: str, stale_before: datetime, answers: dict[str, str]) -> bool: ...

    def stale_running(self, stale_before: datetime) -> list[str]: ...

    def request_cancel(self, run_id: str, user_id: str) -> bool: ...

    def cancel_requested(self, run_id: str) -> bool: ...

    def heartbeat(self, run_id: str) -> bool: ...


def _settled(stop_reason: str) -> bool:
    """A run that interrupt_if_stale ended. A late save from a live process must not undo that."""
    return stop_reason == "interrupted"


class InMemoryRunStore:
    """For tests and local runs without a database."""

    def __init__(self) -> None:
        self.runs: dict[str, StoredRun] = {}

    def get(self, run_id: str, user_id: str) -> StoredRun | None:
        run = self.runs.get(run_id)
        if run is None or run.user_id != user_id:
            return None
        return copy.deepcopy(run)

    def save(self, run: StoredRun) -> bool:
        existing = self.runs.get(run.id)
        if existing is not None and _settled(existing.stop_reason) and not _settled(run.stop_reason):
            return False  # already settled as interrupted; see SqlRunStore.save
        run.updated_at = datetime.now(timezone.utc)
        # A cancel that arrived while the run was working is never lost.
        if existing is not None and existing.cancel_requested:
            run.cancel_requested = True
        self.runs[run.id] = copy.deepcopy(run)
        return True

    def request_cancel(self, run_id: str, user_id: str) -> bool:
        run = self.runs.get(run_id)
        if run is None or run.user_id != user_id:
            return False
        run.cancel_requested = True
        return True

    def cancel_requested(self, run_id: str) -> bool:
        run = self.runs.get(run_id)
        return bool(run and run.cancel_requested)

    def heartbeat(self, run_id: str) -> bool:
        run = self.runs.get(run_id)
        if run is None or run.status != RUNNING:
            return True
        run.updated_at = datetime.now(timezone.utc)
        return run.cancel_requested

    def interrupt_if_stale(self, run_id: str, stale_before: datetime, answers: dict[str, str]) -> bool:
        run = self.runs.get(run_id)
        if run is None or run.status != RUNNING or _aware(run.updated_at) >= stale_before:
            return False
        run.status = CANCELLED if run.cancel_requested else INTERRUPTED
        run.stop_reason = "interrupted"
        run.messages = run.messages + [{"role": "assistant", "text": answers[run.status], "tool_calls": []}]
        run.updated_at = datetime.now(timezone.utc)
        return True

    def stale_running(self, stale_before: datetime) -> list[str]:
        return [r.id for r in self.runs.values() if r.status == RUNNING and _aware(r.updated_at) < stale_before]


P = ParamSpec("P")
R = TypeVar("R")


def _database(method: Callable[P, R]) -> Callable[P, R]:
    """A database error becomes StoreUnavailable. Only the error's type is logged: its text can hold the URL."""

    @functools.wraps(method)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        from sqlalchemy.exc import SQLAlchemyError

        try:
            return method(*args, **kwargs)
        except SQLAlchemyError as exc:
            logger.error("run_store_unavailable operation=%s error=%s", method.__name__, type(exc).__name__)
            raise StoreUnavailable() from None

    return wrapper


class SqlRunStore:
    """The agent_runs table (app/db/models.py, migrations 0002 and 0003)."""

    def __init__(self, sessionmaker: Any):
        self.sessionmaker = sessionmaker

    def ping(self) -> None:
        """Fail unless this role can read its table (readiness)."""
        from sqlalchemy import select

        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            session.execute(select(AgentRun.id).limit(1))

    @_database
    def get(self, run_id: str, user_id: str) -> StoredRun | None:
        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            row = session.get(AgentRun, run_id)
            if row is None or row.user_id != user_id:
                return None
            return StoredRun(
                id=row.id, user_id=row.user_id, status=row.status, stop_reason=row.stop_reason,
                messages=list(row.messages), trace=list(row.trace), proposal_id=row.proposal_id,
                workflow_ids=list(row.workflow_ids), tool_calls=row.tool_calls, model=row.model,
                prompt_version=row.prompt_version, tool_version=row.tool_version,
                input_tokens=row.input_tokens, output_tokens=row.output_tokens,
                cancel_requested=row.cancel_requested,
                created_at=row.created_at, updated_at=row.updated_at,
            )

    @_database
    def save(self, run: StoredRun) -> bool:
        """
            Writes the run. Returns False, and writes nothing, if the row was
            settled as interrupted meanwhile: a live process that finishes after
            its run was declared stuck must not turn it back into completed.
            The row is locked while it is checked (PostgreSQL), so a settle
            cannot slip in between the check and the write.
        """
        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            row = session.get(AgentRun, run.id, with_for_update=True)
            if row is not None and _settled(row.stop_reason) and not _settled(run.stop_reason):
                session.rollback()
                logger.warning("run_save_skipped reason=already_interrupted run_id=%s", run.id)
                return False
            if row is None:
                row = AgentRun(id=run.id, user_id=run.user_id, created_at=run.created_at)
                session.add(row)
            row.status = run.status
            row.stop_reason = run.stop_reason
            row.messages = run.messages
            row.trace = run.trace
            row.proposal_id = run.proposal_id
            row.workflow_ids = run.workflow_ids
            row.tool_calls = run.tool_calls
            row.model = run.model
            row.prompt_version = run.prompt_version
            row.tool_version = run.tool_version
            row.input_tokens = run.input_tokens
            row.output_tokens = run.output_tokens
            # Never clears a cancel that another request set meanwhile.
            row.cancel_requested = bool(row.cancel_requested) or run.cancel_requested
            session.commit()
            return True

    @_database
    def request_cancel(self, run_id: str, user_id: str) -> bool:
        from sqlalchemy import update

        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            # updated_at is set to itself, so onupdate does not run: a cancel is
            # not a sign of life, and must not make a stuck run look fresh again.
            changed = session.execute(
                update(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id)
                .values(cancel_requested=True, updated_at=AgentRun.updated_at)
            ).rowcount
            session.commit()
            return bool(changed)

    @_database
    def cancel_requested(self, run_id: str) -> bool:
        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            row = session.get(AgentRun, run_id)
            return bool(row and row.cancel_requested)

    @_database
    def heartbeat(self, run_id: str) -> bool:
        """
            Called by a working run before every model call and tool call: it
            proves the run is alive (updated_at = now) and returns whether the
            run must stop. It must stop if the user asked to cancel, or if the
            run is no longer running because another request settled it as
            interrupted; its final save would be refused anyway. A run is only
            settled after a whole step's worth of time with no heartbeat.
        """
        from sqlalchemy import select, update

        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            session.execute(update(AgentRun).where(AgentRun.id == run_id, AgentRun.status == RUNNING)
                            .values(updated_at=datetime.now(timezone.utc)))
            session.commit()
            row = session.execute(select(AgentRun.status, AgentRun.cancel_requested)
                                  .where(AgentRun.id == run_id)).one_or_none()
            return row is None or row.status != RUNNING or bool(row.cancel_requested)

    @_database
    def interrupt_if_stale(self, run_id: str, stale_before: datetime, answers: dict[str, str]) -> bool:
        """
            Ends a run left "running" by a crash or a database outage. The
            update only applies if the row is still running and unchanged since
            it was read, so a process that is in fact still working cannot be
            overwritten by a second reader at the same moment.
        """
        from sqlalchemy import update

        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            row = session.get(AgentRun, run_id)
            if row is None or row.status != RUNNING or _aware(row.updated_at) >= stale_before:
                return False
            status = CANCELLED if row.cancel_requested else INTERRUPTED
            messages = list(row.messages) + [{"role": "assistant", "text": answers[status], "tool_calls": []}]
            changed = session.execute(
                update(AgentRun)
                .where(AgentRun.id == run_id, AgentRun.status == RUNNING, AgentRun.updated_at == row.updated_at)
                .values(status=status, stop_reason="interrupted", messages=messages,
                        updated_at=datetime.now(timezone.utc))
            ).rowcount
            session.commit()
            return bool(changed)

    @_database
    def stale_running(self, stale_before: datetime) -> list[str]:
        from sqlalchemy import select

        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            rows = session.execute(select(AgentRun.id, AgentRun.updated_at).where(AgentRun.status == RUNNING)).all()
            return [run_id for run_id, updated in rows if _aware(updated) < stale_before]
