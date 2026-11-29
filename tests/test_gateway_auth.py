"""scripts/gateway_auth.py: credentials come from the environment, or not at all."""

import pytest

from scripts.gateway_auth import PASSWORD_VAR, USER_VAR, optional_basic_auth


def test_nothing_set_means_a_local_server(monkeypatch):
    monkeypatch.delenv(USER_VAR, raising=False)
    monkeypatch.delenv(PASSWORD_VAR, raising=False)

    assert optional_basic_auth() is None


def test_both_set_are_returned_for_the_http_client(monkeypatch):
    monkeypatch.setenv(USER_VAR, "ada")
    monkeypatch.setenv(PASSWORD_VAR, "synthetic-password")

    assert optional_basic_auth() == ("ada", "synthetic-password")


def test_half_set_fails_and_the_message_has_no_secret(monkeypatch):
    monkeypatch.setenv(USER_VAR, "")
    monkeypatch.setenv(PASSWORD_VAR, "synthetic-password")

    with pytest.raises(SystemExit) as caught:
        optional_basic_auth()

    assert "synthetic-password" not in str(caught.value)
    assert USER_VAR in str(caught.value)
    assert PASSWORD_VAR in str(caught.value)
