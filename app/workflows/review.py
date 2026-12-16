"""
    The Project Review scenarios (S1, S2): the read steps and the review pack.

    Everything goes through the HW2 contracts: our DocumentStorage, Team 5's
    CalendarService, Team 4's IssueProvider. Nothing here touches the
    database; app/workflows/engine.py persists what these functions return.
    See docs/CONTRACT_INVENTORY.md for why each read looks the way it does.
"""

import datetime as dt
import re
from typing import Any, Protocol

from calendar_contract import CalendarService
from issue_tracker_contract import Issue

from app.errors import FileNotFoundError, InvalidRequestError
from app.providers.base import DocumentStorage

PROJECT_KEY = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
REVIEW_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$", re.ASCII)  # ASCII: \d also matches other scripts' digits
TRELLO_LIST_ID = re.compile(r"^[0-9a-f]{24}$")


class IssueReader(Protocol):
    def list_issues(self, *, limit: int) -> list[Issue]: ...

# Bounds, so one review never pulls a whole Dropbox folder or Trello board.
MAX_NOTES = 20
MAX_NOTE_BYTES = 64 * 1024
MAX_ISSUES = 100


def validate_inputs(scenario: str, inputs: dict[str, Any]) -> dict[str, Any]:
    """Return the inputs the scenario uses, or raise InvalidRequestError."""
    key = inputs.get("project_key")
    if not isinstance(key, str) or not PROJECT_KEY.fullmatch(key):
        raise InvalidRequestError("project_key must be 1-32 letters, digits, '-' or '_'")
    clean: dict[str, Any] = {"project_key": key.upper()}
    trello_list_id = inputs.get("trello_list_id")
    if trello_list_id is not None:
        if not isinstance(trello_list_id, str) or not TRELLO_LIST_ID.fullmatch(trello_list_id):
            raise InvalidRequestError("trello_list_id must be a full Trello list ID")
        clean["trello_list_id"] = trello_list_id

    if scenario == "prepare_project_review":
        date = inputs.get("review_date")
        if not isinstance(date, str) or not REVIEW_DATE.fullmatch(date) or not real_date(date):
            raise InvalidRequestError("review_date must be YYYY-MM-DD")
        clean["review_date"] = date
        meeting = inputs.get("schedule_meeting")
        if meeting is not None:
            if (
                not isinstance(meeting, dict)
                or not isinstance(meeting.get("start"), str)
                or not isinstance(meeting.get("end"), str)
            ):
                raise InvalidRequestError("schedule_meeting needs start and end")
            clean["schedule_meeting"] = {"start": meeting["start"], "end": meeting["end"]}
    elif scenario != "review_readiness":
        raise InvalidRequestError(f"Unknown scenario: {scenario}")

    unknown = set(inputs) - {"project_key", "review_date", "schedule_meeting", "trello_list_id"}
    if unknown:
        raise InvalidRequestError("Unknown inputs: " + ", ".join(sorted(unknown)))
    return clean


def real_date(text: str) -> bool:
    """A calendar date, so 2026-13-45 is refused instead of naming a review file (found by fuzzing)."""
    try:
        dt.date.fromisoformat(text)
    except ValueError:
        return False
    return True


def notes_folder(project_key: str) -> str:
    return f"/projects/{project_key}/notes"


def review_path(project_key: str, review_date: str) -> str:
    return f"/projects/{project_key}/reviews/{review_date}.md"


def read_notes(storage: DocumentStorage, project_key: str) -> dict[str, Any]:
    try:
        entries = storage.list_files(notes_folder(project_key))
    except FileNotFoundError:
        return {"notes": [], "folder_missing": True}

    files = [e for e in entries if e.type == "file"][:MAX_NOTES]
    notes = []
    for entry in files:
        content = storage.download(entry.path)[:MAX_NOTE_BYTES]
        notes.append({
            "path": entry.path,
            "id": entry.id,
            "modified_at": entry.modified_at,
            "text": content.decode("utf-8", errors="replace"),
        })
    return {"notes": notes, "folder_missing": False}


def read_issues(issues: IssueReader, project_key: str) -> dict[str, Any]:
    # Issues have no project field (contract 1.1.0), so a project's issues are
    # the open ones whose title mentions the key, e.g. "[ATLAS] Fix login".
    pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(project_key)}(?![A-Za-z0-9])", re.IGNORECASE)
    found = issues.list_issues(limit=MAX_ISSUES)
    matching = [{"id": i.id, "title": i.title} for i in found if pattern.search(i.title)]
    return {"issues": matching, "scanned": len(found)}


def read_meetings(calendar: CalendarService, event_ids: list[str]) -> dict[str, Any]:
    # The calendar contract cannot list events, so only meetings our service
    # scheduled (tracked by id) can be read.
    meetings = []
    removed = []
    for event_id in event_ids:
        try:
            event = calendar.get(event_id)
        except FileNotFoundError:
            removed.append(event_id)
            continue
        meetings.append({"id": event.id, "title": event.title, "start": event.start, "end": event.end})
    meetings.sort(key=lambda m: m["start"])
    return {"meetings": meetings, "removed": removed}


def review_pack(project_key: str, review_date: str, notes: dict[str, Any], issues: dict[str, Any], meetings: dict[str, Any]) -> str:
    """The review document S1 proposes to save. Every line cites its source."""
    lines = [f"# {project_key} project review, {review_date}", ""]

    lines += ["## Open issues", ""]
    if issues["issues"]:
        lines += [f"- {i['title']} (issue {i['id']})" for i in issues["issues"]]
    else:
        lines.append("- No open issues mention this project.")

    lines += ["", "## Meetings", ""]
    if meetings["meetings"]:
        lines += [f"- {m['title']}: {m['start']} to {m['end']} (event {m['id']})" for m in meetings["meetings"]]
    else:
        lines.append("- No meetings scheduled through this service.")

    lines += ["", "## Notes", ""]
    if notes["notes"]:
        for note in notes["notes"]:
            first = next((line.strip() for line in note["text"].splitlines() if line.strip()), "(empty)")
            lines.append(f"- {note['path']}: {first}")
    else:
        lines.append(f"- No notes in {notes_folder(project_key)}.")

    lines += ["", "## Agenda", "", "1. Review open issues", "2. Confirm next steps and owners", ""]
    return "\n".join(lines)


def readiness(project_key: str, notes: dict[str, Any] | None, issues: dict[str, Any] | None, meetings: dict[str, Any] | None) -> dict[str, Any]:
    """S2: what is missing for the review. None means that read failed."""
    missing = []
    if notes is not None and not notes["notes"]:
        missing.append(f"No notes in {notes_folder(project_key)}")
    if meetings is not None and not meetings["meetings"]:
        missing.append("No review meeting scheduled through this service")
    return {
        "project_key": project_key,
        "open_issues": None if issues is None else len(issues["issues"]),
        "notes": None if notes is None else len(notes["notes"]),
        "meetings": None if meetings is None else meetings["meetings"],
        "missing": missing,
        "unknown": [name for name, value in (("notes", notes), ("issues", issues), ("meetings", meetings)) if value is None],
    }
