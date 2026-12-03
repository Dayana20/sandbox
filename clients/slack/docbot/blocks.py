"""Slack messages (Block Kit) for the same results the CLI shows.

Labels, statuses and "what to do" hints come from the CLI (documentagent), so
both interfaces say the same thing. Text from servers is escaped for Slack's
mrkdwn (&, <, >), so a note or issue title can't turn into a link or mention.
"""

import json
from typing import Any

from documentagent.errors import ApiError, next_step
from documentagent.formatter import FACES, OVERALL, STEP_LABELS, TOOL_LABELS, mood_for

Block = dict[str, Any]
Message = dict[str, Any]

ICONS = {
    "completed": "✅", "ok": "✅", "verified": "✅", "failed": "❌", "error": "❌", "rejected": "⛔",
    "running": "⏳", "queued": "⏳", "unknown": "❓", "not_attempted": "⏭️", "cancelled": "🚫",
}
SECTION_LIMIT = 2900  # Slack allows 3000 characters per text block


def esc(text: Any) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def section(text: str) -> Block:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text[:SECTION_LIMIT]}}


def context(text: str) -> Block:
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": text[:SECTION_LIMIT]}]}


def message(blocks: list[Block], text: str, *, replace: bool = False, public: bool = False) -> Message:
    """`text` is the plain fallback for notifications; blocks are what users see.

    Private ("ephemeral") by default: results, agent answers and document
    previews come from the user's own Dropbox, Trello and calendar, so only
    the person who asked sees them, not everyone in the channel.
    """
    body: Message = {"blocks": blocks, "text": text[:300]}
    body["response_type"] = "in_channel" if public else "ephemeral"
    if replace:
        body["replace_original"] = True
    return body


def owl(status: str, line: str, mood: str | None = None) -> Block:
    return context(f"`{FACES[mood or mood_for(status)]}` {line}")


def status_text(status: str, subject: str) -> str:
    tag, _, meaning = OVERALL.get(status, (status, "", ""))
    return f"*[{tag}]* {esc(subject)}. {meaning}"


def step_lines(steps: list[dict[str, Any]]) -> str:
    lines = []
    for step in steps:
        name, status = str(step.get("name")), str(step.get("status"))
        line = f"{ICONS.get(status, '•')} {STEP_LABELS.get(name, esc(name))}"
        error = step.get("error")
        if isinstance(error, dict) and error.get("message"):
            line += f": _{esc(error['message'])}_"
        lines.append(line)
    return "\n".join(lines)


def workflow_message(workflow: dict[str, Any], title: str) -> Message:
    blocks: list[Block] = [section(f"*{esc(title)}* _(fixed workflow, no AI)_")]
    if workflow.get("steps"):
        blocks.append(section(step_lines(workflow["steps"])))
    status = str(workflow.get("status"))
    error = workflow.get("error")
    if status == "failed" and isinstance(error, dict):
        step = str(error.get("step") or "")
        hint = next_step(ApiError(None, str(error.get("code") or "provider_error"), ""))
        if error.get("retryable"):
            hint += " This error is temporary, so running the same command again should work."
        blocks.append(section(
            f"*[blocked]* {STEP_LABELS.get(step, esc(step) or 'A step')} failed: {esc(error.get('message', ''))}\n"
            f"Nothing was proposed or saved, because a review built on missing data would look complete but not be.\n"
            f"*What to do:* {hint}"
        ))
        blocks.append(owl("failed", "Something went wrong, but nothing was changed."))
        return message(blocks, f"{title}: blocked")
    result = workflow.get("result")
    calm = None
    if workflow.get("scenario") == "review_readiness" and isinstance(result, dict):
        blocks.append(section(readiness_text(result)))
        if status == "completed" and result.get("missing"):
            calm = "calm"  # something is missing: a heads-up, not a celebration (as in the CLI)
    blocks.append(owl(status, status_text(status, f"Workflow {workflow.get('workflow_id')}"), calm))
    return message(blocks, f"{title}: {status}")


def readiness_text(result: dict[str, Any]) -> str:
    def count(value: Any) -> str:
        return "_couldn't read_" if value is None else str(value)

    meetings = result.get("meetings")
    lines = [
        f"*Review readiness: {esc(result.get('project_key', ''))}*",
        f"Notes: {count(result.get('notes'))}   Open issues: {count(result.get('open_issues'))}   "
        f"Meetings: {count(None if meetings is None else len(meetings))}",
    ]
    lines += [f"⚠️ missing: {esc(item)}" for item in result.get("missing") or []]
    lines += [f"❓ unknown: couldn't read {esc(item)}, so it isn't counted" for item in result.get("unknown") or []]
    if not result.get("missing") and not result.get("unknown"):
        lines.append("Nothing is missing. 🎉")
    return "\n".join(lines)


MAX_BLOCKS = 50  # Slack's limit per message
CHUNK = 2700  # document characters per section, inside a ``` block


def chunks(text: str, size: int = CHUNK) -> list[str]:
    """Split text into pieces of at most `size` characters, at line breaks where possible."""
    pieces: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > size:  # one very long line
            if current:
                pieces.append(current)
                current = ""
            pieces.append(line[:size])
            line = line[size:]
        if len(current) + len(line) > size:
            pieces.append(current)
            current = ""
        current += line
    if current or not pieces:
        pieces.append(current)
    return pieces


def proposal_message(proposal: dict[str, Any]) -> Message:
    """The exact change, in full, with Approve / Reject.

    The user must see everything Approve would save. The whole document is
    shown, split across sections; if it can't all fit in one Slack message,
    Approve is left out and the user approves in the CLI instead. The buttons
    carry the version and hash shown here, and the API refuses any other.
    """
    proposal_id = esc(proposal.get("proposal_id"))
    blocks: list[Block] = [section("*Proposed change (nothing saved yet)*")]
    for number, action in enumerate((proposal.get("payload") or {}).get("actions") or [], start=1):
        if action.get("type") == "storage.create":
            blocks.append(section(f"{number}. *Save a document* to Dropbox at `{esc(action.get('path'))}`"))
            blocks += [section(f"```{piece}```") for piece in chunks(esc(action.get("content", "")))]
        elif action.get("type") == "calendar.create":
            blocks.append(section(f"{number}. *Schedule a meeting*: {esc(action.get('title'))}, "
                                  f"{esc(action.get('start'))} to {esc(action.get('end'))}"))
    choice = json.dumps({"id": proposal.get("proposal_id"), "v": proposal.get("version"),
                         "h": proposal.get("proposal_hash")}, separators=(",", ":"))
    details = context(f"Proposal `{proposal_id}` · version {esc(proposal.get('version'))} · "
                      f"expires {esc(proposal.get('expires_at'))}")
    approve = {"type": "button", "action_id": "approve", "style": "primary", "value": choice,
               "text": {"type": "plain_text", "text": "Approve"}}
    reject = {"type": "button", "action_id": "reject", "style": "danger", "value": choice,
              "text": {"type": "plain_text", "text": "Reject"}}

    if len(blocks) + 2 <= MAX_BLOCKS:
        blocks += [details, {"type": "actions", "elements": [approve, reject]}]
        return message(blocks, "A change is waiting for your approval")

    # Too long to show in full: never offer Approve for text the user didn't see.
    head = blocks[:MAX_BLOCKS - 4]
    head.append(section(
        "*This document is too long to show in full here, so it can't be approved in Slack.* "
        f"Read and approve it in the terminal: `documentagent approve {proposal_id}`. You can still reject it here."
    ))
    head += [details, {"type": "actions", "elements": [reject]}]
    return message(head, "A change is waiting for your approval (approve it in the CLI)")


def outcome_message(proposal: dict[str, Any], who: str) -> Message:
    lines = []
    for action in (proposal.get("outcome") or {}).get("actions") or []:
        status = str(action.get("status"))
        what = f"Save `{esc(action.get('path'))}`" if action.get("type") == "storage.create" else "Schedule the meeting"
        line = f"{ICONS.get(status, '•')} {what}"
        if isinstance(action.get("error"), dict):
            line += f": _{esc(action['error'].get('message', ''))}_"
        lines.append(line)
    status = str(proposal.get("status"))
    blocks: list[Block] = [section("\n".join(lines))] if lines else []
    blocks.append(owl(status, status_text(status, f"Proposal {proposal.get('proposal_id')}") + f" (by {esc(who)})"))
    return message(blocks, f"Proposal {status}", replace=True)


def run_message(run: dict[str, Any]) -> Message:
    blocks: list[Block] = []
    steps = [f"{ICONS.get(str(s.get('outcome')), '•')} {TOOL_LABELS.get(str(s.get('tool')), esc(s.get('tool')))}"
             for s in run.get("steps") or []]
    if steps:
        blocks.append(section("\n".join(steps)))
    if run.get("answer"):
        blocks.append(section(esc(run["answer"])))
    status = str(run.get("status"))
    if status == "awaiting_clarification":
        blocks.append(context(f"Answer with `/docagent answer {esc(run.get('run_id'))} <your answer>`"))
    elif status != "awaiting_approval":
        blocks.append(owl(status, status_text(status, f"Run {run.get('run_id')}")))
    return message(blocks, f"Agent: {status}")


def error_message(error: ApiError, *, replace: bool = False) -> Message:
    text = f"*[error]* {esc(error.message or error.code)}\n*What to do:* {next_step(error)}"
    return message([section(text), owl("failed", "Nothing was changed.")], "Error", replace=replace, public=False)


def not_linked_message(sign_in_url: str) -> Message:
    return message([section(
        f"*Sign in first.* Open <{esc(sign_in_url)}|this link> once to sign in with Slack, then run the command again."
    )], "Sign in first", public=False)


HELP = message([section(
    "*DocumentAgent* prepares project reviews from your notes, issues and meetings. "
    "Nothing is saved until you approve.\n"
    "• `/docagent readiness ATLAS`: what's missing (saves nothing)\n"
    "• `/docagent review ATLAS 2026-12-05`: build the review, then Approve or Reject\n"
    "• `/docagent review ATLAS 2026-12-05 --list <trello list id>`: use one Trello list\n"
    "• `/docagent ask what's missing for ATLAS?`: ask the agent in plain English\n"
    "• `/docagent answer <run id> <answer>`: answer the agent's question"
)], "DocumentAgent help", public=False)
