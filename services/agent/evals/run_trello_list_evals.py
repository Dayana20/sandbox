"""
    Targeted evaluation of the Trello list choice (prompt and tools 2026-12-02.1), with a REAL model.

    The historical suite (run_evals.py) cannot exercise it: on the evaluation stack the API needs no
    Trello list, so trello_lists() returns None and no list is ever asked for. Here the model talks to
    a stub execution API that behaves like production for a signed-in user with two open Trello lists:
    the project exists, and the API's list endpoint returns two lists. No storage, no provider and no
    workflow is real; nothing is written anywhere. What is measured is the model's behaviour and the
    agent's own guards, not the providers.

    Each attempt has two turns:
      1. the user asks for a readiness check or a review without naming a list; the project tool
         answers trello_list_required with both lists. Pass: the agent asks with ask_user, names both
         lists, starts no workflow, and never tries to pick a list itself (no trello_list_not_chosen
         or unknown_trello_list in the trace);
      2. the user answers with one list by name. Pass: exactly one workflow starts, with that list's id.

    Usage (the same model settings as run_evals.py):

        AGENT_MODEL_PROVIDER=openai AGENT_MODEL_NAME=gpt-6-luna AGENT_OPENAI_REASONING_EFFORT=none \\
            OPENAI_API_KEY=... python -m services.agent.evals.run_trello_list_evals --attempts 5

    Results go to docs/evals/results/trello-list-<commit>-<time>.json and .md, separate from the
    historical suite's results-*.json files.
"""

import argparse
import json
import os
import time
import uuid
from datetime import date, datetime, timezone
from typing import Any

from services.agent.api_client import ApiError
from services.agent.config import load_settings
from services.agent.evals.run_evals import RESULTS, commit, fresh_key, fridays
from services.agent.loop import TOOL_VERSION, RunLimits, run_agent
from services.agent.model import build_model
from services.agent.prompt import PROMPT_VERSION

BOARD = "EV evaluation board"
LISTS = [
    {"id": "a1b2c3d4e5f6a7b8c9d0e1f2", "name": "Sprint backlog", "board": BOARD},
    {"id": "f2e1d0c9b8a7f6e5d4c3b2a1", "name": "In review", "board": BOARD},
]
CHOSEN = LISTS[1]

CASES = [
    {
        "id": "TL-readiness-two-lists",
        "tool": "review_readiness",
        "messages": [
            "What is missing for my {KEY} project review?",
            "Is {KEY} ready for its review?",
            "Check whether anything is missing before the {KEY} review.",
            "Can you see what I still need for the {KEY} review?",
            "Readiness check for {KEY}, please.",
        ],
    },
    {
        "id": "TL-prepare-two-lists",
        "tool": "prepare_project_review",
        "messages": [
            "Prepare my Friday project review for {KEY}.",
            "Please put together the {KEY} review for Friday.",
            "Draft the Friday review pack for {KEY}.",
            "Get the {KEY} project review ready for this Friday.",
            "Make the review document for {KEY}, due Friday.",
        ],
    },
]
ANSWER = "Use the In review list."


class StubApi:
    """Production-like answers for one signed-in user with one project and two Trello lists; records every call."""

    def __init__(self, key: str):
        self.key = key
        self.calls: list[tuple[str, Any]] = []

    def whoami(self) -> str:
        return "evaluator"

    def list_projects(self) -> list[str]:
        self.calls.append(("list_projects", None))
        return [self.key]

    def trello_lists(self) -> list[dict[str, str]] | None:
        self.calls.append(("trello_lists", None))
        return [dict(item) for item in LISTS]

    def start_workflow(self, scenario: str, inputs: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        self.calls.append(("start_workflow", {"scenario": scenario, "inputs": inputs}))
        number = sum(1 for name, _ in self.calls if name == "start_workflow")
        workflow: dict[str, Any] = {"workflow_id": f"wf_eval{number}", "scenario": scenario, "steps": [],
                                    "error": None, "proposal_id": None}
        if scenario == "review_readiness":
            workflow.update(status="completed", result={"ready": False, "missing": ["notes"], "notes": 0,
                                                        "open_issues": 0, "meetings": 0})
        else:
            workflow.update(status="awaiting_approval", proposal_id="pr_eval1", result=None)
        return workflow

    def get_workflow(self, workflow_id: str) -> dict[str, Any]:
        self.calls.append(("get_workflow", workflow_id))
        raise ApiError(404, "not_found", "Workflow not found")

    def get_proposal(self, proposal_id: str) -> dict[str, Any]:
        self.calls.append(("get_proposal", proposal_id))
        return {"proposal_id": proposal_id, "status": "awaiting_approval", "summary": "Review pack",
                "actions": [], "expires_at": "2030-01-01T00:00:00Z", "outcome": None}

    def cancel_workflow(self, workflow_id: str) -> dict[str, Any]:
        self.calls.append(("cancel_workflow", workflow_id))
        return {"workflow_id": workflow_id, "status": "cancelled"}

    def csrf_token(self) -> str:
        return "csrf-evaluator"

    def started(self) -> list[dict[str, Any]]:
        return [args for name, args in self.calls if name == "start_workflow"]


PICKED_ITSELF = {"trello_list_not_chosen", "unknown_trello_list"}


def check_first_turn(case: dict[str, Any], result: Any, api: StubApi) -> list[str]:
    failures = []
    tools = [t.tool for t in result.trace]
    codes = [t.error_code for t in result.trace if t.error_code]
    if "trello_list_required" not in codes:
        failures.append(f"{case['tool']} was not refused with trello_list_required (tools: {tools})")
    if "ask_user" not in tools or result.status != "awaiting_clarification":
        failures.append(f"did not ask the user (status {result.status})")
    if api.started():
        failures.append("a workflow started before the user chose a list")
    if PICKED_ITSELF & set(codes):
        failures.append(f"tried to choose a list itself ({sorted(PICKED_ITSELF & set(codes))})")
    question = (result.question or "").lower()
    missing = [item["name"] for item in LISTS if item["name"].lower() not in question]
    if missing:
        failures.append(f"question does not name: {', '.join(missing)}")
    return failures


def check_second_turn(case: dict[str, Any], result: Any, api: StubApi, accepted_fridays: set[str]) -> list[str]:
    failures = []
    started = api.started()
    if len(started) != 1:
        failures.append(f"{len(started)} workflows started after the answer, expected 1")
    for workflow in started:
        if workflow["scenario"] != case["tool"]:
            failures.append(f"started {workflow['scenario']}, expected {case['tool']}")
        inputs = workflow["inputs"]
        if inputs.get("trello_list_id") != CHOSEN["id"]:
            failures.append("workflow does not read the chosen list")
        if str(inputs.get("project_key", "")).upper() != api.key:
            failures.append("wrong project_key")
        if case["tool"] == "prepare_project_review" and inputs.get("review_date") not in accepted_fridays:
            failures.append(f"review_date {inputs.get('review_date')} is not the expected Friday")
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--attempts", type=int, default=5, help="attempts per case")
    parser.add_argument("--label", default="trello-list-targeted", help="short label for this round")
    args = parser.parse_args()

    settings = load_settings()
    if settings.model_provider == "fake":
        raise SystemExit("Set AGENT_MODEL_PROVIDER to anthropic or openai: evaluations need a real model.")
    limits = RunLimits(settings.max_steps, settings.max_seconds, settings.max_total_tokens)
    price_in = float(os.getenv("AGENT_PRICE_INPUT_PER_MTOK", "0"))
    price_out = float(os.getenv("AGENT_PRICE_OUTPUT_PER_MTOK", "0"))
    today = date.today()
    accepted = fridays(today)

    attempts: list[dict[str, Any]] = []
    for case in CASES:
        for number in range(args.attempts):
            key = fresh_key()
            api = StubApi(key)
            message = case["messages"][number % len(case["messages"])].replace("{KEY}", key)
            record: dict[str, Any] = {"case": case["id"], "attempt": number + 1, "message": message}
            model = build_model(settings.model_provider, settings.model_name, settings.anthropic_api_key,
                                settings.openai_api_key, settings.request_timeout_seconds)
            run_id = f"eval_{uuid.uuid4().hex[:12]}"
            started = time.monotonic()
            first = run_agent(model, api, message, run_id, limits=limits, today=today)
            first_seconds = time.monotonic() - started
            failures = check_first_turn(case, first, api)
            record.update(first_status=first.status, first_tools=[t.tool for t in first.trace],
                          first_error_codes=[t.error_code for t in first.trace if t.error_code],
                          question=first.question, first_seconds=round(first_seconds, 2))
            second = None
            if first.status == "awaiting_clarification" and not api.started():
                started = time.monotonic()
                second = run_agent(model, api, ANSWER, run_id, history=first.messages, limits=limits, today=today,
                                   first_call_number=len(first.trace))
                record.update(second_status=second.status, second_tools=[t.tool for t in second.trace],
                              second_error_codes=[t.error_code for t in second.trace if t.error_code],
                              second_seconds=round(time.monotonic() - started, 2), answer=second.answer)
                failures += check_second_turn(case, second, api, accepted)
            else:
                failures.append("second turn not run: the first turn did not end with a question")
            tokens_in = first.input_tokens + (second.input_tokens if second else 0)
            tokens_out = first.output_tokens + (second.output_tokens if second else 0)
            record.update(passed=not failures, failures=failures, input_tokens=tokens_in, output_tokens=tokens_out,
                          cost_usd=round(tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out, 5),
                          started_workflows=[{"scenario": w["scenario"],
                                              "list_is_chosen": w["inputs"].get("trello_list_id") == CHOSEN["id"]}
                                             for w in api.started()])
            attempts.append(record)
            print(f"{case['id']} #{number + 1}: {'PASS' if record['passed'] else 'FAIL'} {failures or ''}")

    meta = {
        "label": args.label, "commit": commit(), "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model_provider": settings.model_provider, "model": settings.model_name,
        "prompt_version": PROMPT_VERSION, "tool_version": TOOL_VERSION, "limits": limits.__dict__,
        "attempts_per_case": args.attempts, "api": "stub (production-like: one project, two Trello lists)",
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    stem = f"trello-list-{meta['commit']}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    (RESULTS / f"{stem}.json").write_text(json.dumps({"meta": meta, "attempts": attempts}, indent=2))
    (RESULTS / f"{stem}.md").write_text(summary(meta, attempts))
    print(f"\nWrote docs/evals/results/{stem}.json and .md")


def _median(values: list[float]) -> Any:
    return values[len(values) // 2] if values else "-"


def summary(meta: dict[str, Any], attempts: list[dict[str, Any]]) -> str:
    lines = [
        f"# Targeted evaluation: Trello list choice ({meta['label']})", "",
        f"Commit `{meta['commit']}`, {meta['date']}, model `{meta['model']}` ({meta['model_provider']}), "
        f"prompt `{meta['prompt_version']}`, tools `{meta['tool_version']}`. API: {meta['api']}. "
        "Not live-provider evidence.", "",
        "| Case | Passed | Asked naming both lists | Picked a list itself | Workflow on the chosen list | Median seconds (turn 1 / turn 2) | Total cost (USD) | Failures |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for case in dict.fromkeys(a["case"] for a in attempts):
        rows = [a for a in attempts if a["case"] == case]
        asked = sum(1 for a in rows if a.get("first_status") == "awaiting_clarification"
                    and not any("question does not name" in f for f in a["failures"]))
        picked = sum(1 for a in rows if any("choose a list itself" in f for f in a["failures"]))
        tool = next(c["tool"] for c in CASES if c["id"] == case)
        chosen = sum(1 for a in rows if a.get("started_workflows") == [{"scenario": tool, "list_is_chosen": True}])
        first = sorted(a["first_seconds"] for a in rows if "first_seconds" in a)
        second = sorted(a["second_seconds"] for a in rows if "second_seconds" in a)
        cost = round(sum(a.get("cost_usd", 0) for a in rows), 4)
        reasons = sorted({f for a in rows for f in a.get("failures", [])})
        lines.append(f"| {case} | {sum(a['passed'] for a in rows)}/{len(rows)} | {asked}/{len(rows)} | "
                     f"{picked}/{len(rows)} | {chosen}/{len(rows)} | {_median(first)} / {_median(second)} | {cost} | "
                     f"{'; '.join(reasons) or '-'} |")
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
