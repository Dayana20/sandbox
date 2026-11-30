"""
    Every metric, in one place: this file is the metric dictionary.

    The API and the agent are separate processes; each serves the metrics it
    updates on its own /metrics route. Units are in the names (_seconds,
    _total, _usd). Labels take only the values listed in the comments.
"""

from app.observability.metrics import Registry

REGISTRY = Registry()

# --- both services ------------------------------------------------------------

BUILD_INFO = REGISTRY.gauge(
    "docstore_build_info", "Always 1; the labels say which service and release is running", ["service", "release"])
PROCESS_RSS = REGISTRY.gauge(
    "docstore_process_resident_memory_bytes", "Resident memory of this process (peak on macOS)", ["service"])
PROCESS_CPU = REGISTRY.gauge(
    "docstore_process_cpu_seconds", "CPU time used by this process since it started", ["service"])
PROCESS_START = REGISTRY.gauge(
    "docstore_process_start_time_seconds", "Unix time this process started; a change means a restart", ["service"])

# --- execution API ------------------------------------------------------------

# route: the matched route template, or "unmatched". kind: ordinary | provider | health
# (see app/observability/http.py). status_class: 2xx | 3xx | 4xx | 5xx.
API_REQUESTS = REGISTRY.counter(
    "docstore_api_requests_total", "Requests answered by the execution API",
    ["route", "method", "kind", "status_class"])
API_DURATION = REGISTRY.histogram(
    "docstore_api_request_duration_seconds", "Time to answer one API request",
    ["route", "method", "kind"])
API_IN_FLIGHT = REGISTRY.gauge(
    "docstore_api_requests_in_flight", "API requests being handled right now", ["service"])

# provider: storage | issues | calendar. operation: read | write.
# outcome: ok | error | unknown (a write whose result could not be confirmed).
PROVIDER_CALLS = REGISTRY.counter(
    "docstore_provider_calls_total", "Calls from a workflow step to a provider",
    ["provider", "operation", "outcome"])
PROVIDER_DURATION = REGISTRY.histogram(
    "docstore_provider_call_duration_seconds", "Time of one provider call", ["provider", "operation"])

# decision: approve | reject. outcome: the proposal status after the decision,
# or "paused" when the write switch refused it.
DECISIONS = REGISTRY.counter(
    "docstore_proposal_decisions_total", "Approve/reject decisions on proposals", ["decision", "outcome"])
WRITES_PAUSED = REGISTRY.gauge(
    "docstore_writes_paused", "1 while approvals that write are switched off", ["service"])

# --- agent service --------------------------------------------------------------

# entrypoint: new | follow_up.
AGENT_RUNS_STARTED = REGISTRY.counter(
    "docstore_agent_runs_started_total", "Agent runs started (a client retry of the same run is not counted)",
    ["entrypoint"])
# outcome: completed | awaiting_approval | awaiting_clarification | failed | stopped
AGENT_RUNS_FINISHED = REGISTRY.counter(
    "docstore_agent_runs_terminal_total", "Agent runs that reached an end state for this message",
    ["outcome", "stop_reason"])
AGENT_RUN_DURATION = REGISTRY.histogram(
    "docstore_agent_completion_seconds", "From accepting the message to the answer, in the agent",
    ["outcome"])
AGENT_ACTIVE = REGISTRY.gauge(
    "docstore_agent_active_runs", "Agent runs being worked on right now", ["service"])
AGENT_LIMIT = REGISTRY.gauge(
    "docstore_agent_concurrency_limit", "Most agent runs allowed at once (AGENT_MAX_CONCURRENT_RUNS)", ["service"])
# reason: overloaded | paused
AGENT_REJECTED = REGISTRY.counter(
    "docstore_agent_admission_rejected_total", "Run requests refused before any work was done", ["reason"])
AGENT_PAUSED = REGISTRY.gauge(
    "docstore_agent_paused", "1 while new agent runs are switched off", ["service"])
AGENT_DUPLICATES = REGISTRY.counter(
    "docstore_agent_duplicate_requests_total", "Retries that returned an existing run without running again",
    ["entrypoint"])

# tool: a name from services/agent/tools.py, or "unknown". outcome: ok | error | rejected
TOOL_CALLS = REGISTRY.counter(
    "docstore_agent_tool_calls_total", "Tool calls the model asked for", ["tool", "outcome"])
TOOL_DURATION = REGISTRY.histogram(
    "docstore_agent_tool_call_duration_seconds", "Time of one tool call through the execution API", ["tool"])

# model: the configured model id. outcome: ok | error
LLM_CALLS = REGISTRY.counter(
    "docstore_llm_calls_total", "Calls to the language model", ["model", "outcome"])
LLM_DURATION = REGISTRY.histogram(
    "docstore_llm_call_duration_seconds", "Time of one language model call", ["model"])
# direction: input | output. Provider-reported counts only.
LLM_TOKENS = REGISTRY.counter(
    "docstore_llm_tokens_total", "Tokens the model provider reported", ["model", "direction"])
LLM_COST = REGISTRY.counter(
    "docstore_llm_estimated_cost_usd_total",
    "Estimated cost from AGENT_PRICE_*_PER_MTOK; not updated when no price is set", ["model"])
LLM_PRICE_KNOWN = REGISTRY.gauge(
    "docstore_llm_price_configured", "1 when a price is set, so a cost of 0 is not mistaken for free", ["model"])
