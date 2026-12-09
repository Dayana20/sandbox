"""Whole terminal sessions against the team's real API and agent (hw3-milestone2).

Only Dropbox, Trello and Google Calendar are fakes (dev/stack.py), and the
agent's model is scripted. Everything the CLI calls is the real code, so these
tests break if the CLI and the services disagree about a format.
"""

import re
from typing import Any

import httpx
from issue_tracker_contract import ErrorCode as IssueCode
from issue_tracker_contract import ServiceError

from dev.stack import Stack
from documentagent.config import Config
from documentagent.main import run as main_run
from documentagent.session import MemoryStore
from documentagent.shell import Shell
from services.agent.model import ModelTurn, ToolCall

from conftest import Cli, Routes, Terminal, make_stack, respond

REVIEW_PATH = "/projects/ATLAS/reviews/2026-12-05.md"


def call(name: str, **arguments: Any) -> ModelTurn:
    return ModelTurn(tool_calls=[ToolCall("c1", name, arguments)])


# --- sign-in --------------------------------------------------------------------


def test_login_asks_the_server_who_you_are(cli: Cli) -> None:
    code, out = cli.run("/login alice")
    assert code == 0 and "Signed in as alice" in out

    code, out = cli.run("/whoami")
    assert code == 0 and "The server says you are alice" in out


def test_login_rejects_a_bad_name_without_calling_the_server(cli: Cli) -> None:
    code, out = cli.run("/login Bad!Name")
    assert code == 2 and "lowercase" in out
    assert cli.shell.session is None


def test_commands_need_sign_in_first(cli: Cli) -> None:
    code, out = cli.run("/readiness ATLAS")
    assert code == 1 and "Run /login" in out


def test_a_token_the_server_refuses_signs_you_out(cli: Cli) -> None:
    from app.core.config import settings

    cli.login()
    settings.auth_mode = "session"  # the server stops accepting dev tokens

    code, out = cli.run("/whoami")

    assert code == 1
    assert "[error]" in out and "Run /login" in out
    assert cli.shell.session is None


def test_logout_forgets_the_session(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("/logout")
    assert code == 0 and "Signed out" in out
    assert cli.shell.store.load(cli.shell.config.api_url) is None


# --- fixed workflow, no AI -------------------------------------------------------


def test_readiness_shows_each_step_and_what_is_missing(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("/readiness atlas")

    assert code == 0
    assert "[done] Read project notes (Dropbox)" in out
    assert "[done] Read open issues (Trello)" in out
    assert "[done] Read review meetings (Google Calendar)" in out
    assert "Notes        2" in out
    assert "Open issues  2" in out
    assert "No review meeting scheduled" in out
    assert "[finished]" in out


def test_review_shows_the_exact_document_and_saves_only_after_approval(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("/review ATLAS 2026-12-05", answers=["a"])

    assert code == 0
    assert "Proposed change (nothing saved yet)" in out
    assert REVIEW_PATH in out
    assert "Fix login" in out  # the full document is shown before approval
    assert "[done] Save " + REVIEW_PATH in out
    assert "Saved, and checked by reading it back" in out
    assert REVIEW_PATH in cli.stack.storage.files


def test_rejecting_saves_nothing(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("/review ATLAS 2026-12-05", answers=["r"])

    assert code == 0
    assert "[rejected]" in out and "Nothing was saved" in out
    assert REVIEW_PATH not in cli.stack.storage.files


def test_decide_later_then_approve_by_id(cli: Cli) -> None:
    cli.login()
    _, out = cli.run("/review ATLAS 2026-12-05", answers=["l"])
    assert "Left waiting; nothing saved" in out
    assert REVIEW_PATH not in cli.stack.storage.files
    proposal_id = cli.shell.last_item
    assert proposal_id and proposal_id.startswith("pr_")

    code, out = cli.run(f"/approve {proposal_id}", answers=["a"])

    assert code == 0 and "Saved, and checked" in out
    assert REVIEW_PATH in cli.stack.storage.files


def test_a_decided_proposal_cannot_be_approved_again(cli: Cli) -> None:
    cli.login()
    cli.run("/review ATLAS 2026-12-05", answers=["r"])
    proposal_id = cli.shell.last_item

    code, out = cli.run(f"/approve {proposal_id}")

    assert "[rejected]" in out
    assert "Approve this exact change?" not in out
    assert REVIEW_PATH not in cli.stack.storage.files


def test_cancel_a_waiting_workflow(cli: Cli) -> None:
    cli.login()
    cli.run("/review ATLAS 2026-12-05", answers=["l"])
    proposal_id = cli.shell.last_item
    _, out = cli.run("/runs " + str(proposal_id))
    workflow = cli.shell.api.get_proposal(str(proposal_id))["workflow_id"]

    code, out = cli.run(f"/cancel {workflow}")
    assert code == 0 and "[cancelled]" in out

    _, out = cli.run(f"/approve {proposal_id}")
    assert "[cancelled]" in out
    assert REVIEW_PATH not in cli.stack.storage.files


def test_bad_review_arguments_show_usage(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("/review ATLAS friday")
    assert code == 2 and "Usage: /review" in out


def test_server_text_is_shown_literally(cli: Cli) -> None:
    cli.stack.issues.create_issue("[ATLAS] [bold red]not markup[/]")
    cli.login()
    _, out = cli.run("/review ATLAS 2026-12-05", answers=["l"])
    assert "[bold red]not markup[/]" in out


# --- forced failure (Level 2: make one step fail) ------------------------------------


def test_a_failed_step_is_named_with_what_to_do_and_nothing_is_saved(tmp_path: Any) -> None:
    down = ServiceError(IssueCode.PROVIDER_ERROR, "Trello is down", provider_involved=True)
    for stack in make_stack(tmp_path, issue_failures={"list_issues": down}):
        cli = Cli(stack, [])
        cli.login()

        code, out = cli.run("/review ATLAS 2026-12-05")

        assert code == 1
        assert "[done] Read project notes (Dropbox)" in out
        assert "[failed] Read open issues (Trello)" in out
        assert "[blocked] Read open issues (Trello) failed" in out
        assert "Nothing was proposed or saved" in out
        assert "What to do:" in out
        assert "Approve this exact change?" not in out
        assert not any(p.startswith("/projects/ATLAS/reviews") for p in stack.storage.files)

        code, out = cli.run("/readiness ATLAS")
        assert "couldn't read" in out and "Couldn't read issues" in out
        assert "[partial]" in out


# --- the agent ---------------------------------------------------------------------


def test_agent_answer_and_its_steps(stack: Stack) -> None:
    cli = Cli(stack, [[call("review_readiness", project_key="ATLAS"),
                       ModelTurn(text="ATLAS has 2 notes and 2 open issues; no meeting yet.")]])
    cli.login()

    code, out = cli.run("What's missing for my ATLAS review?")

    assert code == 0
    assert "[done] Check notes, issues and meetings" in out
    assert "ATLAS has 2 notes" in out
    assert "[finished]" in out


def test_agent_proposal_is_approved_in_the_cli_not_by_the_agent(stack: Stack) -> None:
    cli = Cli(stack, [[call("prepare_project_review", project_key="ATLAS", review_date="2026-12-05"),
                       ModelTurn(text="I prepared the ATLAS review. Nothing is saved until you approve.")]])
    cli.login()

    code, out = cli.run("Prepare my Friday review for ATLAS", answers=["a"])

    assert code == 0
    assert "[done] Prepare the review document" in out
    assert "Proposed change (nothing saved yet)" in out
    assert "Saved, and checked by reading it back" in out
    assert REVIEW_PATH in stack.storage.files


def test_agent_question_then_answer(stack: Stack) -> None:
    cli = Cli(stack, [
        [call("ask_user", question="Which project: ATLAS or BOREALIS?")],
        [call("review_readiness", project_key="BOREALIS"), ModelTurn(text="BOREALIS has 1 note.")],
    ])
    cli.login()

    code, out = cli.run("Is my review ready?")
    assert code == 0
    assert "Which project: ATLAS or BOREALIS?" in out
    assert "Type your answer" in out
    assert cli.shell.clarifying_run

    code, out = cli.run("BOREALIS")
    assert code == 0 and "BOREALIS has 1 note." in out
    assert cli.shell.clarifying_run is None


def test_agent_down_points_at_the_fixed_workflow(stack: Stack) -> None:
    api = Cli(stack, []).shell.api.http._http._transport  # in-process API

    def agent_unreachable(request: httpx.Request) -> httpx.Response:
        if request.url.host == "agent.test":
            raise httpx.ConnectError("refused", request=request)
        return api.handle_request(request)

    terminal = Terminal()
    shell = Shell(Config("http://api.test", "http://agent.test"), MemoryStore(), ui=terminal.ui,
                  transport=httpx.MockTransport(agent_unreachable))
    shell.handle("/login alice")
    terminal.read()

    code = shell.handle("Prepare my review")
    out = terminal.read()
    assert code == 1
    assert "Couldn't reach http://agent.test" in out

    assert shell.handle("/readiness ATLAS") == 0  # the fixed workflow still works


def test_ctrl_c_cancels_the_run_on_the_server() -> None:
    routes = Routes()
    routes.on("GET", "/v1/whoami", lambda r: respond(200, {"id": "alice"}))
    routes.on("POST", "/v1/agent/runs/cancel", lambda r: respond(200, {"run_id": "run_1", "status": "running"}))
    routes.on("GET", "/v1/agent/runs/run_1", lambda r: respond(200, {
        "run_id": "run_1", "status": "cancelled", "answer": "Cancelled after: Check notes, issues and meetings.",
        "steps": [{"step": 1, "tool": "review_readiness", "outcome": "ok"}]}))
    terminal = Terminal()
    shell = Shell(Config("http://api.test", "http://agent.test"), MemoryStore(), ui=terminal.ui,
                  transport=httpx.MockTransport(routes), sleep=lambda _: None, poll_interval=0)
    shell.handle("/login alice")

    def interrupted(message: str, client_request_id: str) -> dict[str, Any]:
        raise KeyboardInterrupt

    shell.agent.start_run = interrupted  # type: ignore[method-assign]
    code = shell.handle("Prepare my Friday review for ATLAS")
    out = terminal.read()

    assert code == 130
    cancel = next(r for r in routes.requests if r.url.path == "/v1/agent/runs/cancel")
    assert b"client_request_id" in cancel.content
    assert "[cancelling]" in out
    assert "[cancelled]" in out and "Cancelled after" in out


# --- other commands ----------------------------------------------------------------


def test_files_lists_dropbox_through_the_api(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("/files /projects/ATLAS/notes")
    assert code == 0 and "standup.md" in out


def test_milestone1_meeting_workflow_still_works(cli: Cli) -> None:
    code, out = cli.run('/meeting "Atlas review" 2026-12-05T10:00:00-05:00 2026-12-05T11:00:00-05:00')
    assert code == 0
    assert "[done] Calendar event: Atlas review" in out
    assert "[done] Follow-up issue: Follow up: Atlas review" in out


def test_one_shot_command_runs_the_same_handler(cli: Cli) -> None:
    cli.login()
    assert main_run(["readiness", "ATLAS"], shell=cli.shell) == 0
    assert "Review readiness: ATLAS" in cli.terminal.read()


def test_unknown_command_and_help(cli: Cli) -> None:
    code, out = cli.run("/nope")
    assert code == 2 and "Unknown command /nope" in out
    code, out = cli.run("/help")
    assert code == 0 and "/readiness <PROJECT>" in out and "/review <PROJECT>" in out


# --- welcome screen and menu ----------------------------------------------------------


def test_signed_out_menu_offers_sign_in_then_shows_the_full_menu(cli: Cli) -> None:
    code, out = cli.run("1", answers=["alice"])

    assert code == 0
    assert "Signed in as alice" in out
    assert "What would you like to do?" in out
    assert "What's missing?" in out and "Prepare a review" in out and "Approve or reject" in out


def test_menu_readiness_lists_projects_to_pick_from(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("1", answers=["1"])

    assert code == 0
    assert "1  ATLAS" in out and "2  BOREALIS" in out
    assert "Review readiness: ATLAS" in out


def test_menu_review_with_meeting(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("2", answers=["ATLAS", "2026-12-05", "y", "", "", "a"])

    assert code == 0
    assert "Schedule a meeting" in out
    assert "[done] Schedule the meeting" in out
    assert REVIEW_PATH in cli.stack.storage.files


def test_menu_decide_defaults_to_the_last_proposal(cli: Cli) -> None:
    cli.login()
    cli.run("/review ATLAS 2026-12-05", answers=["l"])

    code, out = cli.run("4", answers=["", "a"])

    assert code == 0 and "Saved, and checked" in out


def test_a_number_out_of_range_says_what_to_pick(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("42")
    assert code == 2 and "Pick a number from 1 to 9" in out


def test_numbers_answer_the_agent_when_it_asked_a_question(stack: Stack) -> None:
    cli = Cli(stack, [[call("ask_user", question="Which one? 1) ATLAS 2) BOREALIS")],
                      [ModelTurn(text="OK, BOREALIS.")]])
    cli.login()
    cli.run("Is my review ready?")

    _, out = cli.run("2")
    assert "OK, BOREALIS." in out


def test_welcome_screen_and_quit(cli: Cli) -> None:
    cli.terminal.answers.extend(["q"])
    assert cli.shell.repl() == 0
    out = cli.terminal.read()
    assert "(O,O)" in out                                 # the owl
    assert "Sign in to get started" in out
    assert "Everything's awake and ready" in out          # both services really answered
    assert "Tip:" in out
    assert re.search(r"1 +🔑 +Sign in", out)
    assert "guest[/] [magenta]✦" in cli.terminal.prompts[0]
    assert "Bye!" in out


def test_part_of_day() -> None:
    from documentagent.shell import part_of_day

    assert (part_of_day(9), part_of_day(14), part_of_day(20)) == ("Good morning", "Good afternoon", "Good evening")


def test_next_friday() -> None:
    from datetime import date

    from documentagent.shell import next_friday

    assert next_friday(date(2026, 12, 1)) == date(2026, 12, 4)   # Tuesday
    assert next_friday(date(2026, 12, 4)) == date(2026, 12, 11)  # Friday -> next week


def test_owl_warns_when_the_agent_is_down(stack: Stack) -> None:
    api = Cli(stack, []).shell.api.http._http._transport

    def agent_down(request: httpx.Request) -> httpx.Response:
        if request.url.host == "agent.test":
            raise httpx.ConnectError("refused", request=request)
        return api.handle_request(request)

    terminal = Terminal()
    shell = Shell(Config("http://api.test", "http://agent.test"), MemoryStore(), ui=terminal.ui,
                  transport=httpx.MockTransport(agent_down))
    shell.print_banner()
    out = terminal.read()
    assert "the agent (connection_failed) isn't answering" in out
    assert "/review still work" in out


def test_prompt_shows_who_is_signed_in(cli: Cli) -> None:
    cli.login()
    assert "alice[/] [magenta]✦" in cli.shell.prompt_text()


def test_owl_is_happy_when_saved_and_worried_when_a_step_fails(tmp_path: Any) -> None:
    for stack in make_stack(tmp_path):
        cli = Cli(stack, [])
        cli.login()
        _, out = cli.run("/review ATLAS 2026-12-05", answers=["a"])
        assert "(^,^)" in out and "Saved, and checked" in out

    down = ServiceError(IssueCode.PROVIDER_ERROR, "Trello is down", provider_involved=True)
    (tmp_path / "down").mkdir()
    for stack in make_stack(tmp_path / "down", issue_failures={"list_issues": down}):
        cli = Cli(stack, [])
        cli.login()
        _, out = cli.run("/review ATLAS 2026-12-05")
        assert "(o,O)" in out and "What to do:" in out


def test_owl_is_calm_when_something_is_missing_or_rejected(cli: Cli) -> None:
    cli.login()
    _, out = cli.run("/readiness ATLAS")  # no meeting yet
    assert "(O,O)" in out and "(^,^)" not in out
    _, out = cli.run("/review ATLAS 2026-12-05", answers=["r"])
    assert "(O,O)" in out and "Nothing was saved" in out


# --- cold run fixes: answers are checked as they're typed ------------------------------


def test_a_bad_review_date_is_caught_immediately_and_asked_again(cli: Cli) -> None:
    cli.login()
    # project ATLAS, date "1" (Annie's cold run), then a real date, no meeting, approve
    code, out = cli.run("2", answers=["ATLAS", "1", "2026-12-05", "n", "a"])

    assert code == 0
    assert "That isn't a date like 2026-12-05. Try again." in out
    assert out.index("That isn't a date") < out.index("Proposed change")
    assert not any("calendar" in p for p in cli.terminal.prompts[:3])  # asked before any calendar question
    assert REVIEW_PATH in cli.stack.storage.files


def test_bad_meeting_time_and_length_are_asked_again(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("2", answers=["ATLAS", "2026-12-05", "y", "25:99", "10:00", "0", "30", "a"])

    assert code == 0
    assert "That isn't a time like 14:30." in out
    assert "whole number of minutes" in out
    assert "[done] Schedule the meeting" in out


def test_giving_up_after_three_bad_dates_starts_nothing(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("2", answers=["ATLAS", "x", "y", "z"])

    assert code == 2
    assert "nothing was started" in out
    assert not any(p.startswith("/projects/ATLAS/reviews") for p in cli.stack.storage.files)


def test_date_and_time_checks() -> None:
    from documentagent.shell import valid_date, valid_minutes, valid_time

    assert valid_date("2026-12-05") and not valid_date("2026-02-30") and not valid_date("1")
    assert valid_time("9:05") and valid_time("23:59") and not valid_time("24:00") and not valid_time("10")
    assert not valid_time("９:05")  # full-width digit
    assert valid_minutes("60") and not valid_minutes("0") and not valid_minutes("abc") and not valid_minutes("500")
    assert not valid_minutes("²") and not valid_minutes("٦٠")  # isdigit() is True for these; int() can't use "²"
    assert not valid_date("２０２６-12-05")


def test_normal_time_pads_the_hour() -> None:
    from documentagent.shell import normal_time

    assert normal_time("9:05") == "09:05" and normal_time("14:30") == "14:30"



# --- regression tests through the guided review (Yashwanth's review of #112) -----------


def test_guided_review_accepts_a_one_digit_hour(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("2", answers=["ATLAS", "2026-12-05", "y", "9:05", "30", "a"])

    assert code == 0
    assert "That isn't a time" not in out
    assert "2026-12-05T09:05:00" in out  # the meeting really starts at 09:05
    assert "[done] Schedule the meeting" in out


def test_guided_review_reasks_minutes_that_int_cannot_read(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("2", answers=["ATLAS", "2026-12-05", "y", "10:00", "²", "30", "a"])

    assert code == 0
    assert "whole number of minutes" in out
    assert "2026-12-05T10:30:00" in out  # 10:00 + 30 minutes, after the re-ask
    assert "[done] Schedule the meeting" in out


def test_guided_review_reasks_a_date_with_non_ascii_digits(cli: Cli) -> None:
    cli.login()
    code, out = cli.run("2", answers=["ATLAS", "２０２６-12-05", "2026-12-05", "n", "a"])

    assert code == 0
    assert "That isn't a date like 2026-12-05." in out
    assert REVIEW_PATH in cli.stack.storage.files


# --- launch smoke test (docs/evidence/launch/smoke-test-2026-12-07.md) -----------


def test_a_question_from_a_tool_reads_as_needs_your_choice_not_failed() -> None:
    from documentagent.formatter import agent_step_line

    asked = agent_step_line({"tool": "review_readiness", "outcome": "error", "error_code": "trello_list_required"})
    assert "[needs your choice]" in asked.plain and "which Trello list" in asked.plain
    assert "failed" not in asked.plain and "trello_list_required" not in asked.plain

    broken = agent_step_line({"tool": "review_readiness", "outcome": "error", "error_code": "invalid_arguments"})
    assert "[failed]" in broken.plain and "(invalid_arguments)" in broken.plain


def test_clear_clears_the_screen_instead_of_asking_the_agent(stack: Stack) -> None:
    cli = Cli(stack, [])  # a scripted model with no turns: anything sent to the agent would fail
    cli.login()
    code, out = cli.run("clear")
    assert code == 0 and cli.shell.last_item is None  # no agent run was started


def test_terminal_commands_are_not_sent_to_the_agent(stack: Stack) -> None:
    cli = Cli(stack, [])
    cli.login()
    for line in ("ls", "cd ~/notes", "git status"):
        code, out = cli.run(line)
        assert code == 2 and "looks like a terminal command" in out
    assert cli.shell.last_item is None


def test_shell_words_are_still_answers_when_the_agent_asked_something(stack: Stack) -> None:
    cli = Cli(stack, [[call("ask_user", question="Which folder?")], [ModelTurn(text="OK, ls.")]])
    cli.login()
    cli.run("Where are my notes?")

    code, out = cli.run("ls")
    assert code == 0 and "OK, ls." in out


def test_questions_that_start_like_english_still_go_to_the_agent() -> None:
    from documentagent.shell import looks_like_shell

    assert not looks_like_shell("What's missing for ATLAS?")
    assert not looks_like_shell("clear the review notes for ATLAS")  # only a bare "clear" clears
    assert looks_like_shell("LS")


def deployed_shell(routes: Routes) -> tuple[Shell, Terminal]:
    terminal = Terminal()
    shell = Shell(Config("https://reviews.example", "https://reviews.example/agent"), MemoryStore(),
                  ui=terminal.ui, transport=httpx.MockTransport(routes), sleep=lambda _: None, poll_interval=0)
    return shell, terminal


def test_gateway_asking_for_sign_in_counts_as_up_on_the_welcome_screen() -> None:
    routes = Routes()
    routes.on("GET", "/health", lambda r: respond(401, {"error": {"code": "unauthenticated", "message": "x"}}))
    routes.on("GET", "/agent/health", lambda r: respond(401, {"error": {"code": "unauthenticated", "message": "x"}}))
    shell, _ = deployed_shell(routes)

    assert "Everything's awake and ready" in shell.service_mood().plain


def test_signed_out_hint_points_to_slack_sign_in_on_a_real_server() -> None:
    shell, terminal = deployed_shell(Routes())

    assert shell.handle("/readiness ATLAS") == 1
    out = terminal.read()
    assert "sign in with Slack" in out and "/login <name>" not in out


def test_milestone_one_commands_are_local_only_on_a_real_server() -> None:
    shell, terminal = deployed_shell(Routes())

    assert shell.handle("/files") == 2
    assert shell.handle('/meeting "Atlas" 2026-12-05T10:00:00-05:00 2026-12-05T11:00:00-05:00') == 2
    assert "only works on the local stack" in terminal.read()

    shell.handle("/help")
    help_text = terminal.read()
    assert "/readiness" in help_text and "/files" not in help_text and "/meeting" not in help_text
