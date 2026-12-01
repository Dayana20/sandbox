"""
    Where agent runs are kept. The service keeps nothing in process memory
    between requests: every run is saved after each message, so a restart or
    a second agent process continues it.

    Every lookup is by (run id, user id). Another user's run id behaves
    exactly like an id that does not exist.
"""

import copy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol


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

    def save(self, run: StoredRun) -> None: ...

    def request_cancel(self, run_id: str, user_id: str) -> bool: ...

    def cancel_requested(self, run_id: str) -> bool: ...


class InMemoryRunStore:
    """For tests and local runs without a database."""

    def __init__(self) -> None:
        self.runs: dict[str, StoredRun] = {}

    def get(self, run_id: str, user_id: str) -> StoredRun | None:
        run = self.runs.get(run_id)
        if run is None or run.user_id != user_id:
            return None
        return copy.deepcopy(run)

    def save(self, run: StoredRun) -> None:
        run.updated_at = datetime.now(timezone.utc)
        existing = self.runs.get(run.id)
        # A cancel that arrived while the run was working is never lost.
        if existing is not None and existing.cancel_requested:
            run.cancel_requested = True
        self.runs[run.id] = copy.deepcopy(run)

    def request_cancel(self, run_id: str, user_id: str) -> bool:
        run = self.runs.get(run_id)
        if run is None or run.user_id != user_id:
            return False
        run.cancel_requested = True
        return True

    def cancel_requested(self, run_id: str) -> bool:
        run = self.runs.get(run_id)
        return bool(run and run.cancel_requested)


class SqlRunStore:
    """The agent_runs table (app/db/models.py, migration 0002)."""

    def __init__(self, sessionmaker: Any):
        self.sessionmaker = sessionmaker

    def ping(self) -> None:
        """Fail unless this role can read its table (readiness)."""
        from sqlalchemy import select

        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            session.execute(select(AgentRun.id).limit(1))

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

    def save(self, run: StoredRun) -> None:
        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            row = session.get(AgentRun, run.id)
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

    def request_cancel(self, run_id: str, user_id: str) -> bool:
        from sqlalchemy import update

        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            changed = session.execute(
                update(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id)
                .values(cancel_requested=True)
            ).rowcount
            session.commit()
            return bool(changed)

    def cancel_requested(self, run_id: str) -> bool:
        from app.db.models import AgentRun

        with self.sessionmaker() as session:
            row = session.get(AgentRun, run_id)
            return bool(row and row.cancel_requested)
