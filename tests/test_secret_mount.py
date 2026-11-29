"""The Google Calendar token file is only ever read, from a read-only mount.

On the VM the file is mounted into the container as /app/secrets (compose.yaml,
`:ro`), owned by uid 10001 with mode 0400, in a directory the container user can
enter but not list (docs/DEPLOYMENT.md, "Google Calendar token"). These tests
use a made-up token file and no network. They show that Team 5's loader needs
nothing more than read access, so that setup is enough.

What they cannot show is the host's file ownership and Docker's mount: that is
checked on the VM with the commands in DEPLOYMENT.md.
"""

import hashlib
import json
import os
import socket
import stat
from pathlib import Path

import pytest
from team5_calendar.authorization import SCOPES, TokenAuthorization
from team5_calendar.event_provider import CalendarAuthenticationError

from app.core.config import settings
from app.errors import ProviderUnavailableError
from app.integrations.calendar import get_calendar_service


def synthetic_token() -> dict:
    # Every value is made up. The expiry is far in the future, so loading the
    # file needs no refresh and therefore no call to Google.
    return {
        "token": "synthetic-access-token",
        "refresh_token": "synthetic-refresh-token",
        "client_id": "synthetic-client-id.apps.googleusercontent.com",
        "client_secret": "synthetic-client-secret",
        "token_uri": "https://oauth2.googleapis.com/token",
        "scopes": SCOPES,
        "expiry": "2099-01-01T00:00:00Z",
    }


@pytest.fixture
def secrets_dir(tmp_path):
    folder = tmp_path / "secrets"
    folder.mkdir()
    (folder / "team5-token.json").write_text(json.dumps(synthetic_token()))
    return folder


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the token check must not use the network")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


def fingerprint(folder: Path) -> dict[str, tuple[str, int]]:
    return {
        p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
        for p in sorted(folder.iterdir())
    }


def make_read_only(folder: Path) -> None:
    token = folder / "team5-token.json"
    token.chmod(stat.S_IRUSR)  # 0400, like the file on the VM
    if os.name == "posix":
        folder.chmod(stat.S_IRUSR | stat.S_IXUSR)  # no writing in the folder either


def restore(folder: Path) -> None:
    folder.chmod(stat.S_IRWXU)
    (folder / "team5-token.json").chmod(stat.S_IRUSR | stat.S_IWUSR)


def test_the_token_file_loads_from_a_read_only_mount_without_the_network(secrets_dir, no_network):
    make_read_only(secrets_dir)
    try:
        credentials = TokenAuthorization(secrets_dir / "team5-token.json").load()
    finally:
        restore(secrets_dir)

    assert credentials.valid
    assert credentials.has_scopes(SCOPES)


def test_loading_the_token_changes_nothing_in_the_secret_directory(secrets_dir, no_network):
    before = fingerprint(secrets_dir)
    make_read_only(secrets_dir)
    try:
        authorization = TokenAuthorization(secrets_dir / "team5-token.json")
        authorization.load()
        authorization.load()
    finally:
        restore(secrets_dir)

    # Same contents, same modification time, and no new file (no temp file or
    # refreshed copy) next to it.
    assert fingerprint(secrets_dir) == before
    assert [p.name for p in secrets_dir.iterdir()] == ["team5-token.json"]


def test_the_service_is_built_from_the_environment_the_same_way_the_vm_sets_it(
    secrets_dir, monkeypatch, no_network
):
    monkeypatch.setattr(settings, "calendar_impl", "team5")
    monkeypatch.setattr(settings, "team5_token_file", str(secrets_dir / "team5-token.json"))

    # Building the service reads nothing and calls nothing: the token is loaded
    # on the first calendar request.
    assert get_calendar_service() is not None


def test_a_missing_token_file_is_an_authentication_error_not_a_crash(tmp_path):
    with pytest.raises(CalendarAuthenticationError):
        TokenAuthorization(tmp_path / "absent" / "team5-token.json").load()


@pytest.mark.skipif(
    os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs a non-root POSIX user, since root can read any file",
)
def test_a_token_file_the_container_user_cannot_read_is_an_authentication_error(secrets_dir):
    # What happens if the secret directory is mode 700 under another user: the
    # container user cannot enter it. Here the file mode stands in for that.
    token = secrets_dir / "team5-token.json"
    token.chmod(0)
    try:
        with pytest.raises(CalendarAuthenticationError):
            TokenAuthorization(token).load()
    finally:
        token.chmod(stat.S_IRUSR | stat.S_IWUSR)


def test_the_error_for_an_unusable_token_does_not_echo_the_token(secrets_dir):
    token = secrets_dir / "team5-token.json"
    token.write_text('{"refresh_token": "synthetic-refresh-token"')  # truncated JSON

    with pytest.raises(CalendarAuthenticationError) as caught:
        TokenAuthorization(token).load()

    assert "synthetic-refresh-token" not in str(caught.value)
    assert "synthetic-refresh-token" not in repr(caught.value)


def test_the_adapter_reports_an_unusable_token_as_unavailable_without_the_secret(
    secrets_dir, monkeypatch, no_network
):
    token = secrets_dir / "team5-token.json"
    token.write_text("not json, synthetic-refresh-token")
    monkeypatch.setattr(settings, "calendar_impl", "team5")
    monkeypatch.setattr(settings, "team5_token_file", str(token))
    service = get_calendar_service()

    # The caller gets the shared 503 provider_unavailable, and nothing is sent to Google.
    with pytest.raises(ProviderUnavailableError, match="Calendar get failed") as caught:
        service.get("some-event-id")

    assert "synthetic-refresh-token" not in str(caught.value)
