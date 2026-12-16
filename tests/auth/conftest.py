import pytest

from app.core.config import settings


@pytest.fixture(autouse=True)
def allowed_test_workspaces(monkeypatch):
    monkeypatch.setattr(settings, "slack_allowed_workspace_ids", "T123,team,other-team")
