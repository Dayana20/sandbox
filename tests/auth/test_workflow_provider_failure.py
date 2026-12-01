from types import SimpleNamespace
from unittest.mock import Mock

from app.auth.errors import ProviderNotConnected, ProviderReauthRequired
from app.workflows.engine import execute, schedule_meeting


def test_missing_provider_records_failed_action_instead_of_stuck_execution():
    proposal = SimpleNamespace(
        user_id="alice",
        payload={
            "project_key": "ATLAS",
            "actions": [
                {"type": "storage.create", "path": "/test", "content": "data"},
                {"type": "calendar.create"},
            ],
        },
        status="executing",
        outcome=None,
        executed_at=None,
    )

    def missing():
        raise ProviderNotConnected()

    execute(Mock(), proposal, missing, missing)
    assert proposal.status == "failed"
    assert proposal.outcome["actions"][0]["error"]["code"] == "provider_not_connected"
    assert proposal.outcome["actions"][1]["status"] == "not_attempted"
    assert proposal.executed_at is not None


def test_missing_calendar_after_storage_is_reported_as_partial():
    storage = Mock()
    storage.download.return_value = b"data"
    storage.get_metadata.return_value = SimpleNamespace(path="/test", id="file")
    proposal = SimpleNamespace(
        user_id="alice",
        payload={
            "project_key": "ATLAS",
            "actions": [
                {"type": "storage.create", "path": "/test", "content": "data"},
                {"type": "calendar.create"},
            ],
        },
        status="executing",
        outcome=None,
        executed_at=None,
    )

    def unavailable():
        raise ProviderReauthRequired()

    execute(Mock(), proposal, lambda: storage, unavailable)
    assert proposal.status == "partially_completed"
    assert proposal.outcome["actions"][1]["error"]["code"] == "provider_reauth_required"


def test_calendar_verification_failure_after_create_is_unknown():
    calendar = Mock()
    calendar.create.return_value = SimpleNamespace(
        id="event", start="2026-12-04T15:00:00-05:00", end="2026-12-04T15:30:00-05:00",
    )
    calendar.get.side_effect = ProviderReauthRequired()
    outcome = schedule_meeting(calendar, {
        "title": "Review", "start": "2026-12-04T15:00:00-05:00",
        "end": "2026-12-04T15:30:00-05:00",
    })
    assert outcome == {"type": "calendar.create", "status": "unknown", "id": "event"}
