"""The interactive terminal session, in the style of a coding agent's terminal.

Run `documentagent` with no arguments to open it. Plain sentences go to the
agent service; lines starting with / are commands. The one-shot commands in
main.py call the same handlers, so there is one implementation of each.

The shell only shows what the services report. Sign-in, authorization,
approval checks and every change happen on the server.
"""

import random
import re
import shlex
import time
import uuid
import webbrowser
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from rich import box
from rich.console import Console, RenderableType
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from documentagent.agent_client import RUN_TIMEOUT_SECONDS, AgentClient
from documentagent.api_client import ApiClient
from documentagent.auth_client import AuthClient, LoopbackReceiver, Pkce, refresh_lock
from documentagent.config import Config
from documentagent.errors import ApiError
from documentagent.formatter import (
    agent_step_line,
    error_block,
    failed_step_block,
    files_table,
    mood_for,
    outcome_lines,
    owl,
    proposal_panel,
    readiness_summary,
    status_line,
    step_line,
)
from documentagent.http import HttpService
from documentagent.session import Session, SessionStore

OWL = r"""
  ,___,
  (O,O)
  /)__)
 --"-"--
"""

TIPS = [
    "Press Enter any time to see the menu again.",
    "Nothing is saved until you approve the exact change.",
    "Ctrl+C stops the agent mid-thought; finished steps are kept.",
    "Type \"l\" at an approval to decide later; it waits for you.",
    "You can also just ask, e.g. \"What's missing for ATLAS?\"",
]

# Menu label -> icon.
ICONS = {
    "Sign in": "🔑", "Check the services": "🔌", "Help": "📖", "What's missing?": "🔍",
    "Prepare a review": "📝", "Ask in plain English": "💬", "Approve or reject": "✅",
    "Check progress": "📊", "Browse files": "📂", "Sign out": "🚪",
}

DEV_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
# A CLI credential from GET /v1/auth/cli (Dayana's #87): "sfcli_" + 43 url-safe characters.
CLI_TOKEN = re.compile(r"sfcli_[A-Za-z0-9_-]{43}")
TRELLO_LIST_ID = re.compile(r"[0-9a-f]{24}")
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
LOCAL_ONLY_COMMANDS = {"files", "meeting"}
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")  # ASCII digits only: \d also matches other scripts' digits
# Final statuses that mean "it ended the way the user asked" (exit code 0).
# Typed out of habit (launch smoke test: "clear" went to the agent as a question).
CLEAR_WORDS = {"clear", "cls"}
SHELL_WORDS = {"ls", "cd", "pwd", "git", "sudo", "mkdir", "rm", "cp", "mv", "vim", "nano",
               "pip", "pip3", "python", "python3", "uv", "docker", "npm", "brew", "documentagent"}
GOOD_ENDINGS = {"completed", "verified_completed", "rejected", "awaiting_approval", "awaiting_clarification"}


class Ui:
    """Console output plus a way to ask the user something. Swappable in tests."""

    def __init__(self, console: Console | None = None, ask: Callable[[str], str] | None = None) -> None:
        self.console = console or Console(highlight=False)
        self._ask = ask

    def print(self, *items: RenderableType | str) -> None:
        self.console.print(*items)

    def ask(self, prompt: str) -> str:
        if self._ask is not None:
            return self._ask(prompt)
        return self.console.input(prompt)

    def clear(self) -> None:
        """Like the terminal's own clear: blank the screen and its scroll-back."""
        self.console.clear()
        if self.console.is_terminal:
            self.console.file.write("\033[3J")
            self.console.file.flush()

    @contextmanager
    def working(self, message: str) -> Iterator[None]:
        if self.console.is_terminal:
            with self.console.status(message, spinner="dots"):
                yield
        else:
            yield


@dataclass(frozen=True)
class Command:
    handler: Callable[[list[str]], int]
    usage: str
    summary: str


class Shell:
    def __init__(
        self,
        config: Config,
        store: SessionStore,
        *,
        ui: Ui | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        open_url: Callable[[str], object] = webbrowser.open,
        clock: Callable[[], float] = time.time,
        sign_in_timeout: float = 300.0,
        poll_interval: float = 1.0,
        max_polls: int = 30,
    ) -> None:
        self.config = config
        self.store = store
        self.ui = ui or Ui()
        self.sleep = sleep
        self.open_url = open_url
        self.clock = clock
        self.sign_in_timeout = sign_in_timeout
        self.poll_interval = poll_interval
        self.max_polls = max_polls

        self.session: Session | None = store.load(config.api_url)
        self.clarifying_run: str | None = None
        self.last_item: str | None = None
        self.quit_requested = False
        self.menu_shown = False

        def token() -> str | None:
            return self.session["token"] if self.session else None

        self.api = ApiClient(HttpService(config.api_url, token=token, transport=transport))
        self.auth = AuthClient(config.api_url, transport=transport)
        self.agent = AgentClient(
            HttpService(config.agent_url, token=token, transport=transport, timeout=RUN_TIMEOUT_SECONDS)
        )

        self.commands: dict[str, Command] = {
            "menu": Command(self.cmd_menu, "/menu", "Show the main menu"),
            "help": Command(self.cmd_help, "/help", "Show commands"),
            "login": Command(self.cmd_login, "/login [name]",
                             "Sign in with Slack in your browser (a name on the local stack; --token to paste one)"),
            "logout": Command(self.cmd_logout, "/logout", "Sign out on this device"),
            "whoami": Command(self.cmd_whoami, "/whoami", "Show who the server thinks you are"),
            "readiness": Command(self.cmd_readiness, "/readiness <PROJECT> [--list ID]",
                                 "What's missing for a review (no AI, saves nothing)"),
            "review": Command(self.cmd_review, "/review <PROJECT> <YYYY-MM-DD> [start end] [--list ID]",
                              "Prepare a review document (no AI); you approve before it's saved"),
            "approve": Command(self.cmd_approve, "/approve <proposal_id>", "See a proposed change and decide"),
            "reject": Command(self.cmd_reject, "/reject <proposal_id>", "Reject a proposed change"),
            "runs": Command(self.cmd_runs, "/runs [id]", "Show a workflow (wf_), agent run (run_) or proposal (pr_)"),
            "cancel": Command(self.cmd_cancel, "/cancel [id]", "Cancel an agent run or a workflow waiting for approval"),
            "new": Command(self.cmd_new, "/new", "Forget the agent's open question and start over"),
            "files": Command(self.cmd_files, "/files [folder]", "List files in your Dropbox"),
            "meeting": Command(self.cmd_meeting, '/meeting "<title>" <start> <end>',
                               "Milestone 1 workflow: event, notes, issue"),
            "health": Command(self.cmd_health, "/health", "Check that the API and agent are reachable"),
            "quit": Command(self.cmd_quit, "/quit", "Leave (also q or Ctrl+D)"),
        }

    # --- entry points -------------------------------------------------------

    def repl(self) -> int:
        self.print_banner()
        self.show_menu()
        _enable_line_editing(["/" + name for name in self.commands])
        while not self.quit_requested:
            try:
                line = self.ui.ask(self.prompt_text()).strip()
            except EOFError:
                self.ui.print()
                return 0
            except KeyboardInterrupt:
                self.ui.print("\n[dim]Type q to leave.[/]")
                continue
            if not line:
                if not self.clarifying_run:
                    self.show_menu()
                continue
            if line.lower() in {"/quit", "/exit", "exit", "quit", "q"}:
                break
            self.menu_shown = False
            self.handle(line)
            if not self.clarifying_run and not self.quit_requested and not self.menu_shown:
                self.ui.print("[dim]Press Enter for the menu, or type a number, a /command or a question.[/]")
        self.ui.print("[magenta]🦉 Bye! Good luck with the review.[/]")
        return 0

    def handle(self, line: str) -> int:
        """Run one line: a /command or a message for the agent. Returns an exit code."""
        try:
            if not line.lower().startswith(("/login", "/logout", "/help", "/quit", "/health")):
                self.refresh_if_needed()
            if line.startswith("/"):
                return self.run_command(line[1:])
            if not self.clarifying_run and (line.isdigit() or line.lower() in {"m", "menu"}):
                return self.choose(line)
            if not self.clarifying_run and line.strip().lower() in CLEAR_WORDS:
                self.ui.clear()
                return 0
            if not self.clarifying_run and looks_like_shell(line):
                self.ui.print(Text("That looks like a terminal command, so I didn't send it to the agent. "
                                   "Leave with /quit to use your terminal, or type a question or a menu number.",
                                   style="yellow"))
                return 2
            return self.ask(line)
        except ApiError as error:
            self.show_error(error)
            return 1
        except KeyboardInterrupt:
            self.ui.print("\n[yellow]\\[stopped][/] Stopped waiting. The server may still finish what it started; "
                          "check with /runs.")
            return 130

    def run_command(self, text: str) -> int:
        try:
            parts = shlex.split(text)
        except ValueError as error:
            self.ui.print(f"[red]Couldn't read that command:[/] {error}")
            return 2
        if not parts:
            return self.cmd_help([])
        name, args = parts[0].lower(), parts[1:]
        if name == "exit":
            name = "quit"
        command = self.commands.get(name)
        if command is None:
            self.ui.print(Text(f"Unknown command /{name}. Type /help to see commands.", style="red"))
            return 2
        return command.handler(args)

    def show_error(self, error: ApiError) -> None:
        if error.code == "unauthenticated" and self.session:
            self.store.clear(self.config.api_url)
            self.session = None
        url = self.config.agent_url if self.config.agent_url in error.message else self.config.api_url
        self.ui.print(owl("worried", error_block(error, url)))

    def usage(self, name: str) -> int:
        self.ui.print(Text(f"Usage: {self.commands[name].usage}", style="yellow"))
        return 2

    # --- display --------------------------------------------------------------

    def print_banner(self) -> None:
        """The owl says hello, how the services are doing (a real check) and a tip."""
        name = self.session["email"] if self.session and self.session["email"] else None
        bubble = Text()
        bubble.append(f"{part_of_day(datetime.now().hour)}, ", style="bold")
        bubble.append(name or "there", style="bold green" if name else "bold")
        bubble.append("!\n" if name else "! Sign in to get started.\n", style="bold")
        bubble.append_text(self.service_mood())
        bubble.append(f"\nTip: {random.choice(TIPS)}", style="dim italic")

        scene = Table.grid(padding=(0, 1))
        scene.add_column(style="bold yellow")
        scene.add_column(vertical="middle")
        scene.add_column()
        scene.add_row(Text(OWL.strip("\n")), Text("<", style="dim"),
                      Panel(bubble, box=box.ROUNDED, border_style="magenta", padding=(0, 1)))
        self.ui.print()
        self.ui.print(scene)
        self.ui.print(Text.assemble(("\n  DocumentAgent", "bold magenta"), (" · your project review helper", "dim")))

    def service_mood(self) -> Text:
        """Check both services quickly and say how they are, in plain words."""
        down: list[str] = []
        services: tuple[tuple[str, ApiClient | AgentClient], ...] = (("the API", self.api), ("the agent", self.agent))
        for label, service in services:
            try:
                service.health(timeout=3.0)
            except ApiError as error:
                if error.status == 401:
                    # The deployed gateway wants a sign-in first; it answered, so the service is up.
                    continue
                down.append(f"{label} ({error.code})")
        if not down:
            return Text("Everything's awake and ready. ✨", style="green")
        if len(down) == 1 and down[0].startswith("the agent"):
            return Text(f"Heads up: {down[0]} isn't answering, but\n/readiness and /review still work.",
                        style="yellow")
        return Text(f"Hmm, I can't reach {' or '.join(down)}.\nIs local_stack.py running? (see README)", style="yellow")

    def prompt_text(self) -> str:
        if self.clarifying_run:
            return "\n[bold yellow]answer ›[/] "
        user = escape(self.session["email"]) if self.session and self.session["email"] else "guest"
        colour = "green" if self.session else "dim"
        return f"\n[bold {colour}]{user}[/] [magenta]✦[/] "

    # --- the menu ---------------------------------------------------------------

    def menu(self) -> list[tuple[str, str, Callable[[], int]]]:
        """(label, what it does, action). Signed out, only sign-in makes sense."""
        if not self.session:
            return [
                ("Sign in", "Start here", self.guided_login),
                ("Check the services", "Are the API and the agent running?", lambda: self.cmd_health([])),
                ("Help", "Every command, for people who like typing", lambda: self.cmd_help([])),
            ]
        items = [
            ("What's missing?", "Check a project's notes, issues and meetings. Saves nothing", self.guided_readiness),
            ("Prepare a review", "Build the review document; you approve before it's saved", self.guided_review),
            ("Ask in plain English", "Let the agent work it out, e.g. \"Prepare my Friday review\"", self.guided_ask),
            ("Approve or reject", "Decide on a change that's waiting for you", self.guided_decide),
            ("Check progress", "Where a review, run or change stands", self.guided_status),
            ("Browse files", "See what's in your Dropbox", self.guided_files),
            ("Check the services", "Are the API and the agent running?", lambda: self.cmd_health([])),
            ("Sign out", f"Signed in as {self.session['email']}", self.guided_logout),
            ("Help", "Every command, for people who like typing", lambda: self.cmd_help([])),
        ]
        if not self.is_local():
            items = [item for item in items if item[0] != "Browse files"]
        return items

    def show_menu(self) -> None:
        table = Table(box=None, show_header=False, pad_edge=False, padding=(0, 2))
        table.add_column(style="bold magenta", justify="right")
        table.add_column()
        table.add_column(style="bold")
        table.add_column(style="dim")
        for number, (label, description, _) in enumerate(self.menu(), start=1):
            table.add_row(str(number), ICONS.get(label, "•"), label, description)
        table.add_row("q", "👋", "Quit", "")
        self.ui.print()
        self.ui.print(Text("What would you like to do?", style="bold"))
        self.ui.print(table)
        self.ui.print(Text("\nType a number, or just ask a question.", style="dim"))
        self.menu_shown = True

    def cmd_menu(self, args: list[str]) -> int:
        self.show_menu()
        return 0

    def choose(self, choice: str) -> int:
        items = self.menu()
        if choice.lower() in {"m", "menu"}:
            self.show_menu()
            return 0
        index = int(choice) - 1
        if not 0 <= index < len(items):
            self.ui.print(Text(f"Pick a number from 1 to {len(items)}, or q to quit.", style="yellow"))
            return 2
        label, _, action = items[index]
        self.ui.print(Text(f"\n{ICONS.get(label, '•')}  {label}", style="bold magenta"))
        return action()

    # --- guided actions: ask for what's needed, then run the same handlers ----------

    def guided_logout(self) -> int:
        code = self.cmd_logout([])
        self.show_menu()
        return code

    def guided_login(self) -> int:
        if self.is_local():
            name = self.prompt("Your name (lowercase, e.g. alice): ")
            code = self.cmd_login([name]) if name else 2
        else:
            code = self.cmd_login([])  # browser sign-in with Slack
        if self.session:
            self.show_menu()
        return code

    def pick_project(self) -> str | None:
        projects = self.load_projects()
        if projects:
            self.ui.print("Your projects:")
            for number, key in enumerate(projects, start=1):
                self.ui.print(Text.assemble((f"  {number}  ", "bold cyan"), key))
        answer = self.prompt("Which project? (number or name): ")
        if answer.isdigit() and 0 < int(answer) <= len(projects):
            return projects[int(answer) - 1]
        return answer.upper() or None

    def load_projects(self) -> list[str]:
        """The user's projects from GET /v1/projects; the folder listing on older servers."""
        try:
            return self.api.projects()
        except ApiError as error:
            # The local stack has no per-user Dropbox, so it lists its fake storage instead.
            # A real server never falls back to the shared listing.
            if error.code == "provider_not_connected" and not self.is_local():
                self.ui.print(Text("Dropbox isn't connected to your account yet, so I can't list projects. "
                                   "You can still type a project name.", style="yellow"))
                return []
            if error.code not in {"endpoint_missing", "provider_not_connected"}:
                return []
        try:
            return sorted(str(f["name"]) for f in self.api.list_files("/projects") if f.get("type") == "folder")
        except ApiError:
            return []

    def pick_trello_list(self) -> str | None:
        """The Trello list to read issues from: its id, "" to skip Trello, or None to stop.

        Only the local stack can skip it. A real server requires a list (#150), so it is never
        offered as optional there: Enter stops, and a list that can't be loaded says how to fix it.
        """
        local = self.is_local()
        try:
            lists = self.api.trello_lists()
        except ApiError as error:
            if local:
                return ""
            self.ui.print(Text(f"I couldn't load your Trello lists ({error.message}). A review needs one. "
                               f"Connect or reconnect Trello at {self.config.api_url}/v1/connections, "
                               "then pick this option again.", style="yellow"))
            return None
        if not lists:
            if local:
                return ""
            self.ui.print(Text("Your Trello account has no open lists. Create a list with a card that names the "
                               "project, then pick this option again.", style="yellow"))
            return None
        self.ui.print("Your Trello lists:")
        for number, item in enumerate(lists, start=1):
            self.ui.print(Text.assemble((f"  {number}  ", "bold cyan"), str(item.get("name")),
                                        (f"  ({item.get('board')})", "dim")))
        if local:
            answer = self.prompt("Which list? (number, or Enter to skip): ")
            if answer.isdigit() and 0 < int(answer) <= len(lists):
                return str(lists[int(answer) - 1]["id"])
            return ""
        chosen = self.ask_until_valid("Which list? (number): ", "",
                                      lambda a: a.isdigit() and 0 < int(a) <= len(lists),
                                      f"Type a number from 1 to {len(lists)}.")
        return None if chosen is None else str(lists[int(chosen) - 1]["id"])

    def guided_readiness(self) -> int:
        project = self.pick_project()
        if not project:
            return 2
        trello = self.pick_trello_list()
        if trello is None:
            return 2
        return self.cmd_readiness([project] + (["--list", trello] if trello else []))

    def guided_review(self) -> int:
        project = self.pick_project()
        if not project:
            return 2
        friday = next_friday(date.today()).isoformat()
        # Each answer is checked as soon as it's typed (cold run: a bad date used to be
        # noticed only after the calendar questions, so the user had to start over).
        day = self.ask_until_valid(f"Review date, YYYY-MM-DD (Enter for Friday {friday}): ", friday,
                                   valid_date, "That isn't a date like 2026-12-05.")
        if day is None:
            return 2
        args = [project, day]
        trello = self.pick_trello_list()
        if trello is None:
            return 2
        if self.prompt("Also put the review meeting on your calendar? \\[y/N]: ").lower() in {"y", "yes"}:
            start_at = self.ask_until_valid("Start time, HH:MM (Enter for 10:00): ", "10:00",
                                            valid_time, "That isn't a time like 14:30.")
            minutes = self.ask_until_valid("How many minutes? (Enter for 60): ", "60",
                                           valid_minutes, "Use a whole number of minutes from 5 to 480.")
            if start_at is None or minutes is None:
                return 2
            start = datetime.fromisoformat(f"{day}T{normal_time(start_at)}").astimezone()
            end = start + timedelta(minutes=int(minutes))
            args += [start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")]
        return self.cmd_review(args + (["--list", trello] if trello else []))

    def guided_ask(self) -> int:
        question = self.prompt("What would you like? ")
        return self.ask(question) if question else 2

    def guided_decide(self) -> int:
        last = self.last_item if self.last_item and self.last_item.startswith("pr_") else ""
        hint = f" (Enter for {last})" if last else ""
        proposal = self.prompt(f"Proposal id, starts with pr_{hint}: ") or last
        return self.cmd_approve([proposal]) if proposal else 2

    def guided_status(self) -> int:
        hint = f" (Enter for {self.last_item})" if self.last_item else ""
        item = self.prompt(f"Id of a review (wf_), run (run_) or change (pr_){hint}: ") or self.last_item
        return self.cmd_runs([item]) if item else 2

    def guided_files(self) -> int:
        folder = self.prompt("Folder (Enter for /projects): ") or "/projects"
        return self.cmd_files([folder])

    def cmd_help(self, args: list[str]) -> int:
        self.ui.print("[bold]Easiest:[/] press Enter for the menu and type a number.\n")
        self.ui.print("[bold]Ask in plain English[/] (uses the agent), for example:")
        self.ui.print("  [cyan]What's missing for my ATLAS review?[/]")
        self.ui.print("  [cyan]Prepare my Friday review for ATLAS[/]\n")
        self.ui.print("[bold]Or use the fixed workflow[/] (no AI): [cyan]/readiness ATLAS[/], "
                      "[cyan]/review ATLAS 2026-12-05[/]\n")
        self.ui.print("[bold]Commands[/]")
        for name, command in self.commands.items():
            if name in LOCAL_ONLY_COMMANDS and not self.is_local():
                continue
            self.ui.print(Text.assemble(("  " + command.usage.ljust(44), "cyan"), command.summary))
        self.ui.print(f"\n[dim]Connected to {self.config.api_url} (agent {self.config.agent_url}). "
                      "Start with --local for the services on this computer, "
                      "or set DOCUMENTAGENT_API_URL for another server.[/]")
        return 0

    # --- account ----------------------------------------------------------------

    def sign_in_hint(self) -> str:
        if self.is_local():
            return "Run /login <name> first."
        return "Run /login (or pick Sign in from the menu) to sign in with Slack."

    def is_local(self) -> bool:
        """The local stack (dev sign-in) rather than a real server."""
        host = urlsplit(self.config.api_url).hostname or ""
        return host in LOCAL_HOSTS or host.endswith(".test")

    def cmd_login(self, args: list[str]) -> int:
        """/login alice (local stack), /login (real server: Slack in the browser), /login --token."""
        if self.session:
            self.ui.print(Text(f"Already signed in as {self.session['email']}. Use /logout to switch."))
            return 0
        if len(args) > 1:
            return self.usage("login")
        if not args and not self.is_local():
            return self.pkce_sign_in()
        if args[:1] == ["--token"]:
            token = self.paste_sign_in()
            if token is None:
                return 2
        else:
            name = (args[0] if args else self.prompt("Name to sign in as (dev sign-in, e.g. alice): ")).lower()
            if not DEV_NAME.fullmatch(name):
                self.ui.print("[yellow]Use 1-32 lowercase letters, digits, - or _, starting with a letter.[/]")
                return 2
            token = f"dev:{name}"

        self.session = Session(token=token, email="")
        try:
            me = self.api.whoami()  # the server decides who this token is
        except ApiError:
            self.session = None
            raise
        self.session = Session(token=token, email=str(me.get("id", "")))
        self.store.save(self.config.api_url, self.session)  # OS keychain, or a 0600 file
        self.ui.print(Text.assemble(("[done] ", "bold green"), f"Signed in as {self.session['email']}"))
        return 0

    def pkce_sign_in(self) -> int:
        """Slack sign-in in the browser; the code comes back to this machine (OAuth code + PKCE)."""
        pkce = Pkce.new()
        with LoopbackReceiver() as receiver:
            url = self.auth.authorize_url(pkce, receiver.redirect_uri)
            self.ui.print("Opening your browser to sign in with Slack. If it doesn't open, visit:")
            self.ui.print(Text("  " + url, style="underline"))
            self.open_url(url)
            with self.ui.working("(-,-) waiting for you to approve in the browser... (Ctrl+C to stop)"):
                answer = receiver.wait(self.sign_in_timeout)
        if answer is None:
            self.ui.print("[yellow]Sign-in timed out; nothing was saved. Run /login to try again.[/]")
            return 1
        if answer.get("state") != pkce.state:  # not the request this CLI started
            self.ui.print("[red]Sign-in answer didn't match this request, so it was ignored. Run /login again.[/]")
            return 1
        if "code" not in answer:
            reason = answer.get("error", "not approved")
            self.ui.print(Text(f"Sign-in didn't finish ({reason}). Run /login to try again.", style="yellow"))
            return 1
        tokens = self.auth.exchange_code(answer["code"], receiver.redirect_uri, pkce.verifier)
        self.session = Session(token=tokens.access_token, email="", refresh_token=tokens.refresh_token,
                               expires_at=self.clock() + tokens.expires_in)
        try:
            me = self.api.whoami()
        except ApiError:
            self.session = None
            raise
        self.session["email"] = str(me.get("id", ""))
        self.store.save(self.config.api_url, self.session)
        self.ui.print(Text.assemble(("[done] ", "bold green"), f"Signed in as {self.session['email']}"))
        return 0

    def paste_sign_in(self) -> str | None:
        """Backup: paste a credential generated at /v1/auth/cli (7 days, shown once)."""
        page = f"{self.config.api_url}/v1/auth/cli"
        self.ui.print(Text.assemble("Sign in with Slack, open ", (page, "underline"),
                                    ", click Generate credential and copy it."))
        self.open_url(page)
        token = self.prompt("Paste the credential here (it is not shown again): ")
        if not token:
            return None
        if not CLI_TOKEN.fullmatch(token):
            self.ui.print("[yellow]That doesn't look like a CLI credential (it starts with sfcli_). "
                          "Generate a new one and paste the whole thing.[/]")
            return None
        return token

    def refresh_if_needed(self) -> None:
        """Renew the 15-minute access token shortly before it expires, one terminal at a time."""
        session = self.session
        if not session or "refresh_token" not in session or session.get("expires_at", 0) - self.clock() > 60:
            return
        with refresh_lock():
            stored = self.store.load(self.config.api_url)  # another terminal may have just renewed it
            if stored and stored.get("expires_at", 0) - self.clock() > 60:
                self.session = stored
                return
            current = stored or session
            try:
                tokens = self.auth.refresh(current["refresh_token"])
            except ApiError as error:
                if error.code == "unauthenticated":
                    self.store.clear(self.config.api_url)
                    self.session = None
                raise
            self.session = Session(token=tokens.access_token, email=current["email"],
                                   refresh_token=tokens.refresh_token, expires_at=self.clock() + tokens.expires_in)
            self.store.save(self.config.api_url, self.session)

    def cmd_logout(self, args: list[str]) -> int:
        if not self.session:
            self.ui.print("You're not signed in.")
            return 0
        if self.session["token"].startswith("sfcli_"):
            try:
                if "refresh_token" in self.session:  # revoke the whole family, even if the access token expired
                    self.auth.revoke(self.session["refresh_token"])
                else:
                    self.api.revoke_cli_credential()  # the token stops working at the API and the agent
            except ApiError as error:
                if error.code != "unauthenticated":  # already expired or revoked: nothing to revoke
                    self.ui.print(Text(f"Couldn't reach the server to revoke your credential ({error.code}). "
                                       "It stays valid until it expires; sign out again later to revoke it.",
                                       style="yellow"))
                    return 1
        self.store.clear(self.config.api_url)
        self.session = None
        self.clarifying_run = None
        self.ui.print("[green]\\[done][/] Signed out.")
        return 0

    def cmd_whoami(self, args: list[str]) -> int:
        if not self.require_login():
            return 1
        me = self.api.whoami()
        self.ui.print(Text.assemble("The server says you are ", (str(me.get("id", "?")), "green")))
        return 0

    # --- fixed workflows (no AI) ---------------------------------------------------

    def cmd_readiness(self, args: list[str]) -> int:
        args, trello = take_list_option(args)
        if trello is False:
            return self.bad_list_id()
        if len(args) != 1:
            return self.usage("readiness")
        if not self.require_login():
            return 1
        project = args[0].upper()
        inputs: dict[str, Any] = {"project_key": project}
        if trello:
            inputs["trello_list_id"] = trello
        return self.run_workflow("review_readiness", inputs, f"Checking what's missing for the {project} review")

    def cmd_review(self, args: list[str]) -> int:
        args, trello = take_list_option(args)
        if trello is False:
            return self.bad_list_id()
        if len(args) not in (2, 4) or not DATE.fullmatch(args[1]):
            self.ui.print(Text("Meeting times are optional, RFC 3339 with an offset, "
                               "e.g. 2026-12-05T10:00:00-05:00", style="dim"))
            return self.usage("review")
        if not self.require_login():
            return 1
        project, date = args[0].upper(), args[1]
        inputs: dict[str, Any] = {"project_key": project, "review_date": date}
        if len(args) == 4:
            inputs["schedule_meeting"] = {"start": args[2], "end": args[3]}
        if trello:
            inputs["trello_list_id"] = trello
        return self.run_workflow("prepare_project_review", inputs, f"Preparing the {project} review for {date}")

    def bad_list_id(self) -> int:
        self.ui.print(Text(f"--list needs a full Trello list ID: 24 characters, 0-9 and a-f. "
                           f"Find yours at {self.config.api_url}/v1/trello-picker", style="yellow"))
        return 2

    def run_workflow(self, scenario: str, inputs: dict[str, Any], title: str) -> int:
        self.ui.print(Text.assemble((title, "bold"), (" (fixed workflow, no AI)", "dim")))
        with self.ui.working("(-,-) reading notes, issues and meetings..."):
            workflow = self.api.start_workflow(scenario, inputs, idempotency_key=f"cli:{uuid.uuid4()}")
        return self.show_workflow(workflow, decide=True)

    def show_workflow(self, workflow: dict[str, Any], *, decide: bool) -> int:
        workflow_id = str(workflow.get("workflow_id"))
        self.last_item = workflow_id
        for step in workflow.get("steps") or []:
            self.ui.print(step_line(step))
        status = str(workflow.get("status"))

        if status == "failed" and workflow.get("error"):
            self.ui.print(owl("worried", failed_step_block(workflow)))
            return 1
        if workflow.get("scenario") == "review_readiness" and workflow.get("result"):
            self.ui.print(readiness_summary(workflow["result"]))
        if status == "awaiting_approval" and workflow.get("proposal_id"):
            if decide:
                return self.review_proposal(str(workflow["proposal_id"]))
            self.ui.print(Text(f"Decide with /approve {workflow['proposal_id']} or /reject {workflow['proposal_id']}",
                               style="yellow"))
        self.ui.print(owl(self.workflow_mood(workflow), status_line(status, f"Workflow {workflow_id}")))
        return 0 if status in GOOD_ENDINGS or status == "cancelled" else 1

    # --- approvals ---------------------------------------------------------------

    def review_proposal(self, proposal_id: str) -> int:
        """Show the exact change and send the user's decision. The API enforces it."""
        proposal = self.api.get_proposal(proposal_id)
        self.last_item = proposal_id
        if proposal.get("status") != "awaiting_approval":
            return self.show_proposal_result(proposal)

        self.ui.print()
        self.ui.print(proposal_panel(proposal))
        while True:
            try:
                answer = self.ui.ask("Approve this exact change? \\[a]pprove / \\[r]eject / \\[l]ater: ")
            except EOFError:
                answer = "l"
            answer = answer.strip().lower()
            if answer in {"a", "approve", "r", "reject", "l", "later"}:
                break
            self.ui.print("Please type a, r or l.")
        if answer.startswith("l"):
            self.ui.print(Text(f"Left waiting; nothing saved. Decide later with /approve {proposal_id} "
                               f"or /reject {proposal_id}.", style="yellow"))
            return 0
        return self.decide(proposal, "approve" if answer.startswith("a") else "reject")

    def decide(self, proposal: dict[str, Any], decision: str) -> int:
        proposal_id = str(proposal["proposal_id"])
        with self.ui.working("Saving, then reading it back to check..." if decision == "approve" else "Rejecting..."):
            result = self.api.decide(proposal_id, decision, int(proposal["version"]), str(proposal["proposal_hash"]))
        return self.show_proposal_result(result)

    def show_proposal_result(self, proposal: dict[str, Any]) -> int:
        for line in outcome_lines(proposal):
            self.ui.print(line)
        status = str(proposal.get("status"))
        self.ui.print(owl(mood_for(status), status_line(status, f"Proposal {proposal.get('proposal_id')}")))
        return 0 if status in GOOD_ENDINGS else 1

    def cmd_approve(self, args: list[str]) -> int:
        if len(args) != 1:
            return self.usage("approve")
        if not self.require_login():
            return 1
        return self.review_proposal(args[0])

    def cmd_reject(self, args: list[str]) -> int:
        if len(args) != 1:
            return self.usage("reject")
        if not self.require_login():
            return 1
        proposal = self.api.get_proposal(args[0])
        if proposal.get("status") != "awaiting_approval":
            return self.show_proposal_result(proposal)
        return self.decide(proposal, "reject")

    # --- the agent ---------------------------------------------------------------

    def ask(self, message: str) -> int:
        if not self.require_login():
            return 1
        client_request_id = f"cli:{uuid.uuid4()}"
        answering = self.clarifying_run
        try:
            with self.ui.working("(-,-) the owl is thinking... (Ctrl+C to cancel)"):
                if answering:
                    run = self.agent.answer(answering, message)
                else:
                    run = self.agent.start_run(message, client_request_id)
        except KeyboardInterrupt:
            self.clarifying_run = None
            return self.cancel_waiting(answering, client_request_id)
        self.clarifying_run = None
        return self.show_run(run, interactive=True)

    def cancel_waiting(self, run_id: str | None, client_request_id: str) -> int:
        """Ctrl+C while the agent was working: cancel on the server, then show where it stopped."""
        self.ui.print("\n[yellow]\\[cancelling][/] Asking the agent to stop...")
        run = self.agent.cancel_run(run_id) if run_id else self.agent.cancel_request(client_request_id)
        for _ in range(self.max_polls):
            if run.get("status") != "running":
                break
            self.sleep(self.poll_interval)
            run = self.agent.get_run(str(run["run_id"]))
        self.show_run(run, interactive=False)
        return 130

    def show_run(self, run: dict[str, Any], *, interactive: bool) -> int:
        run_id = str(run.get("run_id"))
        self.last_item = run_id
        for step in run.get("steps") or []:
            self.ui.print(agent_step_line(step))
        if run.get("answer"):
            self.ui.print()
            self.ui.print(Markdown(str(run["answer"])))

        status = str(run.get("status"))
        if status == "awaiting_clarification":
            if interactive:
                self.clarifying_run = run_id
                self.ui.print(Text("\nType your answer (or /new to start over).", style="yellow"))
            else:
                self.ui.print(Text(f"\nThe agent is waiting for your answer on {run_id}.", style="yellow"))
            return 0
        if status == "awaiting_approval" and run.get("proposal_id"):
            if interactive:
                return self.review_proposal(str(run["proposal_id"]))
            self.ui.print(Text(f"Decide with /approve {run['proposal_id']}", style="yellow"))
            return 0
        said = status_line(status, f"Run {run_id}")
        if status == "failed":
            said.append("\nWhat to do: try again in a minute, or use the fixed workflow (/readiness, /review), "
                        "which doesn't need the agent.", style="dim")
        elif status == "stopped":
            said.append("\nWhat to do: ask something narrower, or use /readiness or /review.", style="dim")
        self.ui.print(owl(mood_for(status), said))
        return 0 if status in GOOD_ENDINGS or status == "running" else 1

    @staticmethod
    def workflow_mood(workflow: dict[str, Any]) -> str:
        """Readiness with something missing is a calm 'heads up', not a celebration."""
        result = workflow.get("result") or {}
        if workflow.get("status") == "completed" and isinstance(result, dict) and result.get("missing"):
            return "calm"
        return mood_for(str(workflow.get("status")))

    def cmd_quit(self, args: list[str]) -> int:
        self.quit_requested = True
        return 0

    def cmd_new(self, args: list[str]) -> int:
        self.clarifying_run = None
        self.ui.print("[dim]Started over. Your next message starts a new request.[/]")
        return 0

    # --- runs, cancel ---------------------------------------------------------------

    def cmd_runs(self, args: list[str]) -> int:
        item_id = args[0] if args else self.last_item
        if not item_id:
            self.ui.print("Nothing yet in this session. Usage: /runs <id>")
            return 2
        if not self.require_login():
            return 1
        if item_id.startswith("run_"):
            return self.show_run(self.agent.get_run(item_id), interactive=False)
        if item_id.startswith("pr_"):
            return self.show_proposal_result(self.api.get_proposal(item_id))
        return self.show_workflow(self.api.get_workflow(item_id), decide=False)

    def cmd_cancel(self, args: list[str]) -> int:
        item_id = args[0] if args else self.last_item
        if not item_id:
            self.ui.print("Nothing to cancel. Usage: /cancel <id>")
            return 2
        if not self.require_login():
            return 1
        if item_id.startswith("run_"):
            self.clarifying_run = None
            run = self.agent.cancel_run(item_id)
            self.ui.print(owl("calm", status_line(str(run.get("status")), f"Run {item_id}")))
            return 0
        if item_id.startswith("pr_"):
            self.ui.print("A proposal isn't cancelled; reject it instead: /reject " + item_id)
            return 2
        workflow = self.api.cancel_workflow(item_id)
        self.ui.print(owl("calm", status_line(str(workflow.get("status")), f"Workflow {item_id}")))
        return 0

    # --- other ------------------------------------------------------------------------

    def local_only(self, name: str) -> bool:
        """/files and /meeting use the Milestone 1 routes, which only the local stack serves."""
        if self.is_local():
            return True
        self.ui.print(f"[yellow]/{name} only works on the local stack (documentagent --local).[/] "
                      "On the deployed product, use /readiness or /review.")
        return False

    def cmd_files(self, args: list[str]) -> int:
        if not self.local_only("files"):
            return 2
        path = args[0] if args else "/"
        with self.ui.working("Loading files..."):
            files = self.api.list_files(path)
        self.ui.print(files_table(path, files))
        return 0

    def cmd_meeting(self, args: list[str]) -> int:
        if not self.local_only("meeting"):
            return 2
        if len(args) != 3:
            self.ui.print(Text("Times are RFC 3339 with an offset, e.g. 2026-11-27T10:00:00-05:00", style="dim"))
            return self.usage("meeting")
        title, start, end = args
        self.ui.print("  [cyan]\\[working][/] Create calendar event, save notes document, open follow-up issue")
        with self.ui.working("Working..."):
            result = self.api.create_meeting(title, start, end)
        event, document, issue = result["event"], result["document"], result["issue"]
        self.ui.print(Text.assemble(("  [done] ", "green"),
                                    f"Calendar event: {event.get('title')} ({event.get('start')} to {event.get('end')})"))
        self.ui.print(Text.assemble(("  [done] ", "green"), f"Notes document: {document.get('path')}"))
        self.ui.print(Text.assemble(("  [done] ", "green"), f"Follow-up issue: {issue.get('title')}"))
        return 0

    def cmd_health(self, args: list[str]) -> int:
        code = 0
        services: tuple[tuple[str, ApiClient | AgentClient], ...] = (("API", self.api), ("Agent", self.agent))
        for name, service in services:
            try:
                body = service.health()
                self.ui.print(Text.assemble(("[done] ", "green"),
                                            f"{name} is up: {body.get('status', 'ok')} ({service.base_url})"))
            except ApiError as error:
                if error.status == 401:
                    # The deployed gateway asks for a sign-in before it lets anything through to the
                    # agent: it answered, so it is up.
                    self.ui.print(Text.assemble(("[done] ", "green"),
                                                f"{name} is up ({service.base_url}); sign in to use it"))
                    continue
                code = 1
                self.ui.print(Text.assemble(("[failed] ", "red"), f"{name} not reachable: {error.message}"))
        return code

    # --- helpers --------------------------------------------------------------------

    def require_login(self) -> bool:
        if self.session:
            return True
        self.ui.print(f"[yellow]You're not signed in.[/] {self.sign_in_hint()}")
        return False

    def ask_until_valid(self, text: str, default: str, check: Callable[[str], bool], problem: str,
                        attempts: int = 3) -> str | None:
        """Ask again (up to `attempts` times) until the answer passes `check`. Enter takes the default."""
        for _ in range(attempts):
            answer = self.prompt(text) or default
            if check(answer):
                return answer
            self.ui.print(Text(f"{problem} Try again.", style="yellow"))
        self.ui.print("[yellow]Stopped; nothing was started. Pick the option again when you're ready.[/]")
        return None

    def prompt(self, text: str) -> str:
        try:
            return self.ui.ask(text).strip()
        except EOFError:
            return ""


def _enable_line_editing(words: list[str]) -> None:
    """Arrow-key history and Tab completion for /commands, when readline exists."""
    try:
        import readline
    except ImportError:
        return

    def complete(text: str, state: int) -> str | None:
        matches = [w for w in words if w.startswith(text)]
        return matches[state] if state < len(matches) else None

    readline.set_completer(complete)
    readline.set_completer_delims(" ")
    if "libedit" in (readline.__doc__ or ""):
        readline.parse_and_bind("bind ^I rl_complete")
    else:
        readline.parse_and_bind("tab: complete")


def next_friday(today: date) -> date:
    """The coming Friday (a week ahead if today is Friday)."""
    return today + timedelta(days=(4 - today.weekday()) % 7 or 7)


def part_of_day(hour: int) -> str:
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


def take_list_option(args: list[str]) -> tuple[list[str], str | None | bool]:
    """Pull "--list <id>" out of the arguments. False means it was given but isn't a Trello list ID."""
    if "--list" not in args:
        return args, None
    at = args.index("--list")
    value = args[at + 1].lower() if at + 1 < len(args) else ""
    rest = args[:at] + args[at + 2:]
    return (rest, value) if TRELLO_LIST_ID.fullmatch(value) else (rest, False)


def valid_date(text: str) -> bool:
    if not DATE.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def valid_time(text: str) -> bool:
    """H:MM or HH:MM, ASCII digits only (e.g. 9:05 or 14:30)."""
    if not re.fullmatch(r"[0-9]{1,2}:[0-9]{2}", text):
        return False
    hours, minutes = (int(part) for part in text.split(":"))
    return hours < 24 and minutes < 60


def normal_time(text: str) -> str:
    """9:05 -> 09:05, the form datetime.fromisoformat needs. Call only after valid_time."""
    hours, minutes = text.split(":")
    return f"{int(hours):02d}:{minutes}"


def valid_minutes(text: str) -> bool:
    """A whole number of minutes from 5 to 480, ASCII digits only (str.isdigit() also accepts e.g. '²')."""
    return re.fullmatch(r"[0-9]{1,3}", text) is not None and 5 <= int(text) <= 480


def looks_like_shell(line: str) -> bool:
    """A terminal command typed into the shell by habit, e.g. "ls" or "cd ~/notes"."""
    words = line.split()
    return bool(words) and words[0].lower() in SHELL_WORDS
