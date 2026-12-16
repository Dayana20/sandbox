import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    number = int(value)
    if number <= 0:
        raise ValueError(f"{name} must be a positive number")
    return number


@dataclass(frozen=True)
class AgentSettings:
    """
        Settings for the agent service, read from the environment.

        The agent never holds provider credentials. It only knows where the
        execution API is and which model to use.
    """

    # Where the stateless execution API (Shini's service) runs.
    execution_api_url: str
    # fake | anthropic | openai
    model_provider: str
    # The exact model id, e.g. a Claude or GPT model name. Required for a live
    # model so the evaluation results always say which model produced them.
    model_name: str | None
    anthropic_api_key: str | None
    openai_api_key: str | None
    # Bounds for one run of the loop.
    max_steps: int
    max_seconds: int
    max_total_tokens: int
    # Timeout for one call to the execution API or the model.
    request_timeout_seconds: int
    # Most runs worked on at once; more are refused with 429 (services/agent/admission.py).
    max_concurrent_runs: int = 4
    # Local and evaluation stacks list projects from the shared Dropbox account
    # (GET /files). Production never does: ENV=production lists each user's own.
    shared_storage: bool = False


def load_settings() -> AgentSettings:
    return AgentSettings(
        execution_api_url=os.getenv("EXECUTION_API_URL", "http://127.0.0.1:8000").rstrip("/"),
        model_provider=os.getenv("AGENT_MODEL_PROVIDER", "fake"),
        model_name=os.getenv("AGENT_MODEL_NAME") or None,
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        max_steps=_int("AGENT_MAX_STEPS", 6),
        max_seconds=_int("AGENT_MAX_SECONDS", 60),
        max_total_tokens=_int("AGENT_MAX_TOTAL_TOKENS", 30000),
        request_timeout_seconds=_int("AGENT_REQUEST_TIMEOUT_SECONDS", 30),
        max_concurrent_runs=_int("AGENT_MAX_CONCURRENT_RUNS", 4),
        shared_storage=os.getenv("ENV", "development") != "production",
    )
