"""Run the team's real API (port 8000) and agent (port 8001) locally, with fake providers.

No Dropbox, Trello or Google accounts are needed: notes and issues for the
projects ATLAS and BOREALIS are seeded in memory (dev/stack.py). Sign in with
`/login <any name>` (the API's dev sign-in). Data is lost when you stop it.

    python clients/cli/dev/local_stack.py                  # everything works
    python clients/cli/dev/local_stack.py --fail issues    # Trello is "down": shows a failed step

The agent uses the model from your environment, like services/agent:
AGENT_MODEL_PROVIDER=anthropic AGENT_MODEL_NAME=... ANTHROPIC_API_KEY=...
Without a key it still runs and answers that no model is configured; the
fixed workflow (/readiness, /review) needs no model.
"""

import argparse
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AUTH_MODE", "dev")

import uvicorn  # noqa: E402
from calendar_contract import CalendarError  # noqa: E402
from calendar_contract import ErrorCode as CalendarCode  # noqa: E402
from issue_tracker_contract import ErrorCode as IssueCode  # noqa: E402
from issue_tracker_contract import ServiceError  # noqa: E402

from dev.stack import Stack  # noqa: E402
from services.agent.config import load_settings  # noqa: E402
from services.agent.model import Model, build_model  # noqa: E402

FAILURES: dict[str, dict[str, Any]] = {
    "issues": {"issue_failures": {"list_issues": ServiceError(
        IssueCode.PROVIDER_ERROR, "Trello is not responding", provider_involved=True)}},
    "calendar": {"calendar_failures": {"create": CalendarError(
        CalendarCode.PROVIDER_UNAVAILABLE, "Google Calendar is not responding", retryable=True)}},
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fail", choices=sorted(FAILURES), help="Make one provider fail on purpose")
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--agent-port", type=int, default=8001)
    args = parser.parse_args()

    db = Path(tempfile.mkdtemp()) / "local.db"
    stack = Stack(f"sqlite:///{db}", **(FAILURES[args.fail] if args.fail else {})).install()

    settings = load_settings()

    def model() -> Model:
        return build_model(settings.model_provider, settings.model_name, settings.anthropic_api_key,
                           settings.openai_api_key, settings.request_timeout_seconds)

    agent = stack.agent(model, api_url=f"http://127.0.0.1:{args.api_port}")

    api_server = uvicorn.Server(uvicorn.Config(stack.api, host="127.0.0.1", port=args.api_port, log_level="warning"))
    threading.Thread(target=api_server.run, daemon=True).start()
    print(f"API   http://127.0.0.1:{args.api_port}   (dev sign-in, fake Dropbox/Trello/Calendar)")
    print(f"Agent http://127.0.0.1:{args.agent_port}   (model: {settings.model_provider})")
    if args.fail:
        print(f"Forced failure: {args.fail}")
    print("In another terminal: documentagent   then   /login alice   then   /readiness ATLAS")
    uvicorn.run(agent, host="127.0.0.1", port=args.agent_port, log_level="warning")


if __name__ == "__main__":
    main()
