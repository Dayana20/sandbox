"""`documentagent` entry point.

    documentagent                      open the interactive session (the deployed product)
    documentagent --local              the same, against clients/cli/dev/local_stack.py
    documentagent login                sign in with Slack
    documentagent ask "..."            one request to the agent, then exit
    documentagent readiness ATLAS      fixed workflow, no AI, saves nothing
    documentagent review ATLAS 2026-12-05   fixed workflow, no AI, asks before saving

Every one-shot command runs the same handler as its /command in the shell.
"""

import argparse
import shlex
import sys
from collections.abc import Sequence

from documentagent import __version__
from documentagent.config import Config
from documentagent.session import SessionStore, default_store
from documentagent.shell import Shell

# one-shot command -> (positional args, help)
ONE_SHOT: dict[str, tuple[list[str], str]] = {
    "login": (["name?"], "Sign in with Slack (a name on the local stack)"),
    "logout": ([], "Sign out on this device"),
    "whoami": ([], "Show who the server thinks you are"),
    "readiness": (["project"], "What's missing for a review (no AI, saves nothing)"),
    "review": (["project", "date"], "Prepare a review document (no AI); you approve it"),
    "approve": (["proposal_id"], "See a proposed change and decide"),
    "reject": (["proposal_id"], "Reject a proposed change"),
    "runs": (["id"], "Show a workflow, agent run or proposal"),
    "cancel": (["id"], "Cancel an agent run or a waiting workflow"),
    "files": (["folder?"], "List files in your Dropbox (local stack only)"),
    "meeting": (["title", "start", "end"], "Milestone 1 workflow (local stack only)"),
    "health": ([], "Check the API and agent are reachable"),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="documentagent",
        description="Prepare project reviews from your notes, issues and calendar. "
        "Run with no command to open the interactive session.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--local", action="store_true",
        help="Use the services on this computer (clients/cli/dev/local_stack.py) instead of the deployed product",
    )
    parser.add_argument("--api-url", help="Execution API URL (default: $DOCUMENTAGENT_API_URL or the deployed product)")
    parser.add_argument("--agent-url", help="Agent service URL (default: $DOCUMENTAGENT_AGENT_URL or <api-url>/agent)")

    commands = parser.add_subparsers(dest="command")
    ask = commands.add_parser("ask", help="Send one request to the agent")
    ask.add_argument("message", nargs="+")
    for name, (args, help_text) in ONE_SHOT.items():
        sub = commands.add_parser(name, help=help_text)
        for arg in args:
            if arg.endswith("?"):
                sub.add_argument(arg[:-1], nargs="?")
            else:
                sub.add_argument(arg)
    return parser


def run(argv: Sequence[str] | None = None, *, shell: Shell | None = None, store: SessionStore | None = None) -> int:
    args = build_parser().parse_args(argv)
    if shell is None:
        config = Config.from_env(args.api_url, args.agent_url, local=args.local)
        shell = Shell(config, store or default_store())

    if args.command is None:
        return shell.repl()
    if args.command == "ask":
        return shell.handle(" ".join(args.message))

    values = [getattr(args, a.rstrip("?")) for a in ONE_SHOT[args.command][0]]
    line = "/" + " ".join([args.command] + [shlex.quote(v) for v in values if v is not None])
    return shell.handle(line)


def main() -> None:
    try:
        sys.exit(run())
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
