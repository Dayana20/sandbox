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
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class RunStore(Protocol):
    def get(self, run_id: str, user_id: str) -> StoredRun | None: ...

    def save(self, run: StoredRun) -> None: ...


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
        self.runs[run.id] = copy.deepcopy(run)


class SqlRunStore:
    """The agent_runs table (app/db/models.py, migration 0002)."""

    def __init__(self, sessionmaker: Any):
        self.sessionmaker = sessionmaker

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
            session.commit()
