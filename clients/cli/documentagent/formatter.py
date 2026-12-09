"""How things look in the terminal. No product rules live here.

Every string that came from a server goes through Text (not markup), so a
file name or issue title containing [brackets] can't restyle the output.
"""

from typing import Any

from rich import box
from rich.console import Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from documentagent.errors import ApiError, next_step

# Workflow step name (app/workflows/engine.py) -> what the user sees.
STEP_LABELS: dict[str, str] = {
    "read_storage": "Read project notes (Dropbox)",
    "read_issues": "Read open issues (Trello)",
    "read_calendar": "Read review meetings (Google Calendar)",
}

# Agent tool name (services/agent/tools.py) -> what the user sees.
TOOL_LABELS: dict[str, str] = {
    "find_projects": "Look up matching projects",
    "find_trello_lists": "Look up your Trello lists",
    "review_readiness": "Check notes, issues and meetings",
    "prepare_project_review": "Prepare the review document",
    "get_workflow_status": "Check a workflow",
    "get_proposal": "Read the proposed change",
    "ask_user": "Ask you a question",
}

# Step or action status -> (tag, style)
STATUS_STYLE: dict[str, tuple[str, str]] = {
    "queued": ("waiting", "dim"),
    "running": ("working", "cyan"),
    "completed": ("done", "green"),
    "ok": ("done", "green"),
    "verified": ("done", "green"),
    "failed": ("failed", "red"),
    "error": ("failed", "red"),
    "rejected": ("refused", "red"),
    "unknown": ("unknown", "yellow"),
    "not_attempted": ("skipped", "dim"),
    "cancelled": ("cancelled", "yellow"),
}

# Tool error codes that mean "the user has to choose", not "something broke" -> what to show.
NEEDS_CHOICE: dict[str, str] = {
    "trello_list_required": "which Trello list to read",
    "ambiguous_project": "which project you mean",
}

# Workflow, proposal or run status -> (tag, style, plain-English meaning)
OVERALL: dict[str, tuple[str, str, str]] = {
    "running": ("working", "cyan", "Still working."),
    "awaiting_approval": ("waiting", "yellow", "Waiting for your approval. Nothing has been saved yet."),
    "awaiting_clarification": ("waiting", "yellow", "Waiting for your answer."),
    "completed": ("finished", "green", "Finished."),
    "verified_completed": ("finished", "green", "Saved, and checked by reading it back."),
    "partially_completed": ("partial", "yellow", "Finished, but part of it could not be done (see above)."),
    "failed": ("blocked", "red", "Stopped because a step failed (see above)."),
    "uncertain": ("unknown", "yellow", "A change may have been made but couldn't be confirmed. Check before retrying."),
    "stopped": ("stopped", "yellow", "Stopped at a safety limit before finishing."),
    "cancelled": ("cancelled", "yellow", "Cancelled. Anything already finished was kept; nothing else will run."),
    "rejected": ("rejected", "yellow", "You rejected it. Nothing was saved."),
    "expired": ("expired", "yellow", "It expired before anyone approved it. Run the workflow again."),
    "executing": ("working", "cyan", "Saving now."),
}


# The owl's face for each mood. It reacts to results; the words stay the same.
FACES = {"happy": "(^,^)", "worried": "(o,O)", "thinking": "(-,-)", "calm": "(O,O)"}
HAPPY = {"completed", "verified_completed"}
WORRIED = {"failed", "uncertain", "partially_completed", "stopped", "expired"}


def mood_for(status: str) -> str:
    if status in HAPPY:
        return "happy"
    if status in WORRIED:
        return "worried"
    return "calm"


def owl(mood: str, message: RenderableType) -> Table:
    """A small owl whose face shows the mood, saying the message in a bubble."""
    border = {"happy": "green", "worried": "red", "thinking": "cyan"}.get(mood, "magenta")
    body = Text(f" ,___,\n {FACES.get(mood, FACES['calm'])}\n /)__)", style="bold yellow")
    scene = Table.grid(padding=(0, 1))
    scene.add_column()
    scene.add_column(vertical="middle")
    scene.add_column()
    scene.add_row(body, Text("<", style="dim"),
                  Panel(message, box=box.ROUNDED, border_style=border, padding=(0, 1), expand=False))
    return scene


def tag(label: str, style: str) -> Text:
    return Text(f"[{label}]", style=style)


def step_line(step: dict[str, Any]) -> Text:
    """One workflow step: [done] Read open issues (Trello)."""
    name, status = str(step.get("name", "?")), str(step.get("status", "?"))
    label, style = STATUS_STYLE.get(status, (status, ""))
    line = Text("  ")
    line.append_text(tag(label, style))
    line.append(f" {STEP_LABELS.get(name, name)}")
    error = step.get("error")
    if isinstance(error, dict) and error.get("message"):
        line.append(f": {error['message']}", style="red")
    return line


def agent_step_line(step: dict[str, Any]) -> Text:
    """One agent tool call: [done] Check notes, issues and meetings."""
    tool, outcome = str(step.get("tool", "?")), str(step.get("outcome", "?"))
    label, style = STATUS_STYLE.get(outcome, (outcome, ""))
    code = step.get("error_code")
    if code in NEEDS_CHOICE:
        # Nothing failed: the tool refused to guess and the agent is about to ask (launch smoke test).
        label, style = "needs your choice", "yellow"
    line = Text("  ")
    line.append_text(tag(label, style))
    line.append(f" {TOOL_LABELS.get(tool, tool)}")
    if code in NEEDS_CHOICE:
        line.append(f": {NEEDS_CHOICE[code]}", style="yellow")
    elif code:
        line.append(f" ({code})", style="red")
    return line


def status_line(status: str, subject: str = "") -> Text:
    label, style, meaning = OVERALL.get(status, (status, "", ""))
    line = tag(label, "bold " + style if style else "bold")
    if subject:
        line.append(f" {subject}.")
    if meaning:
        line.append(f" {meaning}")
    return line


def error_block(error: ApiError, api_url: str = "") -> Text:
    text = Text()
    text.append("[error] ", style="bold red")
    text.append(error.message or error.code)
    text.append("\n        What to do: ", style="dim")
    text.append(next_step(error, api_url))
    if error.request_id:
        text.append(f"\n        Request ID: {error.request_id}", style="dim")
    return text


def failed_step_block(workflow: dict[str, Any]) -> Text:
    """Which step failed, why, and what to do next. Nothing was proposed."""
    error = workflow.get("error") or {}
    step = str(error.get("step") or "")
    text = Text()
    text.append("[blocked] ", style="bold red")
    text.append(f"{STEP_LABELS.get(step, step or 'A step')} failed")
    if error.get("message"):
        text.append(f": {error['message']}")
    if error.get("code"):
        text.append(f" ({error['code']})", style="dim")
    text.append("\n          Nothing was proposed or saved, because a review built on missing data would look "
                "complete but not be.", style="dim")
    text.append("\n          What to do: ", style="dim")
    hint = next_step(ApiError(error.get("status"), str(error.get("code") or "provider_error"), ""))
    if error.get("retryable"):
        hint += " This error is temporary, so running the same command again should work."
    text.append(hint)
    return text


def readiness_summary(result: dict[str, Any]) -> RenderableType:
    """S2 review_readiness: counts, what is missing, what couldn't be read."""
    rows = Table.grid(padding=(0, 2))
    rows.add_column(style="bold")
    rows.add_column()

    def count(value: Any) -> Text:
        return Text("couldn't read", style="yellow") if value is None else Text(str(value))

    meetings = result.get("meetings")
    rows.add_row("Notes", count(result.get("notes")))
    rows.add_row("Open issues", count(result.get("open_issues")))
    rows.add_row("Meetings", count(None if meetings is None else len(meetings)))
    parts: list[RenderableType] = [rows]
    for item in result.get("missing") or []:
        parts.append(Text.assemble(("  missing  ", "yellow"), str(item)))
    for item in result.get("unknown") or []:
        parts.append(Text.assemble(("  unknown  ", "yellow"), f"Couldn't read {item}, so it isn't counted."))
    if not result.get("missing") and not result.get("unknown"):
        parts.append(Text("  Nothing is missing.", style="green"))
    return Panel(Group(*parts), title=Text(f"Review readiness: {result.get('project_key', '')}"),
                 title_align="left", border_style="cyan")


def proposal_panel(proposal: dict[str, Any]) -> Panel:
    """The exact change approval would make, from GET /v1/proposals/{id}."""
    payload = proposal.get("payload") or {}
    parts: list[RenderableType] = []
    for number, action in enumerate(payload.get("actions") or [], start=1):
        kind = action.get("type")
        if kind == "storage.create":
            parts.append(Text.assemble((f"{number}. Save a document", "bold"), " to Dropbox at ",
                                       (str(action.get("path")), "cyan")))
            parts.append(Panel(Text(str(action.get("content", ""))), border_style="dim"))
        elif kind == "calendar.create":
            parts.append(Text.assemble((f"{number}. Schedule a meeting", "bold"), " in Google Calendar: ",
                                       (str(action.get("title", "")), "cyan"),
                                       f", {action.get('start')} to {action.get('end')}"))
        else:
            parts.append(Text(f"{number}. {kind}: {action}"))
    hash_ = str(proposal.get("proposal_hash", ""))
    parts.append(Text(f"\nProposal {proposal.get('proposal_id')} · version {proposal.get('version')} · "
                      f"hash {hash_[:12]}… · expires {proposal.get('expires_at')}", style="dim"))
    return Panel(Group(*parts), title="Proposed change (nothing saved yet)", title_align="left", border_style="yellow")


def outcome_lines(proposal: dict[str, Any]) -> list[Text]:
    """What approval actually did, per action, from the proposal's outcome."""
    lines: list[Text] = []
    for action in (proposal.get("outcome") or {}).get("actions") or []:
        status = str(action.get("status", "?"))
        label, style = STATUS_STYLE.get(status, (status, ""))
        line = Text("  ")
        line.append_text(tag(label, style))
        if action.get("type") == "storage.create":
            line.append(f" Save {action.get('path')}")
        elif action.get("type") == "calendar.create":
            line.append(" Schedule the meeting")
        else:
            line.append(f" {action.get('type')}")
        error = action.get("error")
        if isinstance(error, dict) and error.get("message"):
            line.append(f": {error['message']}", style="red")
        lines.append(line)
    return lines


def files_table(path: str, files: list[dict[str, Any]]) -> RenderableType:
    if not files:
        return Text(f"  {path} is empty.", style="dim")
    table = Table(title=Text(path), title_justify="left", box=None, pad_edge=False)
    table.add_column("Name")
    table.add_column("Type", style="dim")
    table.add_column("Size", justify="right")
    table.add_column("Modified", style="dim")
    for item in files:
        kind = str(item.get("type") or ("folder" if item.get("size") is None else "file"))
        name = str(item.get("name", "?")) + ("/" if kind == "folder" else "")
        table.add_row(Text(name), kind, _size(item.get("size")), Text(str(item.get("modified_at") or "")))
    return table


def _size(size: Any) -> str:
    if not isinstance(size, int):
        return ""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return str(size)
