"""The built image with a real database and controlled providers.

For local verification only (tests/stack/compose.verification.yaml). It wraps the
observability fake stack (scripts/observability/fake_stack.py), which refuses
ENV=production, and adds what that needs for an end-to-end check: seeded
project notes, and a scripted model that can also prepare a review, so the
approval path is exercised. Nothing here is in the release image.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI

from scripts.observability import fake_stack

PROJECTS = ("ATLAS", "LTATLAS")


def api_app() -> FastAPI:
    app = fake_stack.api_app()

    from app.api.routes import v1_workflows
    from app.dependencies import get_document_storage

    # One in-memory storage for both the workflow routes and /files.
    storage = app.dependency_overrides[v1_workflows.storage_factory]()()
    app.dependency_overrides[get_document_storage] = lambda: storage
    for key in PROJECTS:
        storage.upload(f"/projects/{key}/notes/week.md", b"Decided to ship on Friday.\n")
    return app


class PreparingModel(fake_stack.ScriptedModel):
    """Calls prepare_project_review when asked to prepare; otherwise the base script."""

    _PREPARE = re.compile(r"(?i)prepare .*\b(LT[A-Z0-9]{1,30})\b.*?(\d{4}-\d{2}-\d{2})")

    def next_turn(self, system: str, messages: Sequence[dict[str, Any]], tools: Sequence[Any]) -> Any:
        from services.agent.model import ModelTurn, ToolCall

        last = messages[-1]
        if last["role"] == "user":
            match = self._PREPARE.search(last["content"])
            if match:
                return ModelTurn(
                    tool_calls=[ToolCall("c1", "prepare_project_review",
                                         {"project_key": match.group(1), "review_date": match.group(2)})],
                    input_tokens=900, output_tokens=40,
                )
        return super().next_turn(system, messages, tools)


def agent_app() -> FastAPI:
    # The fake stack looks the class up each time it builds a model, so the
    # replacement has to stay. This process exists only for verification.
    fake_stack.ScriptedModel = PreparingModel  # type: ignore[misc]
    return fake_stack.agent_app()
