import pytest
from rich.console import Console

from documentagent.errors import NEXT_STEPS, ApiError, next_step
from documentagent.formatter import error_block

# Every code the execution API and agent return on hw3-milestone2.
API_CODES = [
    "invalid_request", "unauthenticated", "forbidden", "permission_denied", "not_found", "conflict",
    "file_too_large", "invalid_operation", "provider_error", "provider_unavailable", "provider_not_configured",
    "provider_not_connected", "provider_reauth_required", "writes_paused", "database_unavailable",
    "idempotency_error", "idempotency_conflict", "idempotency_in_progress", "idempotency_outcome_unknown",
    "idempotency_unavailable", "method_not_allowed", "http_error", "internal_error",
    "overloaded", "agent_paused", "execution_api_error",
]


@pytest.mark.parametrize("code", API_CODES)
def test_every_error_code_has_a_next_step(code: str) -> None:
    assert NEXT_STEPS.get(code), f"no next step for {code}"


def render(error: ApiError, api_url: str = "") -> str:
    console = Console(record=True, width=120, color_system=None)
    console.print(error_block(error, api_url))
    return console.export_text()


def test_error_block_shows_message_next_step_and_request_id() -> None:
    text = render(ApiError(503, "provider_unavailable", "Calendar is down", "req-9"))
    assert "Calendar is down" in text
    assert "Try again in a minute" in text
    assert "req-9" in text


def test_connection_hint_names_the_url() -> None:
    assert "http://x.test" in next_step(ApiError(None, "connection_failed", "nope"), api_url="http://x.test")


def test_server_text_cannot_inject_terminal_markup() -> None:
    assert "[bold red]sneaky[/]" in render(ApiError(400, "invalid_request", "[bold red]sneaky[/]"))


def test_unknown_code_still_gets_a_hint() -> None:
    assert "What to do:" in render(ApiError(500, "brand_new_code", "?"))
