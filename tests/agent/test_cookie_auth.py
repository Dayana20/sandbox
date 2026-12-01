"""
    The agent accepts the CLI's Authorization header or the browser's session
    cookie, forwards only that credential, and requires the session's CSRF
    token on a cookie POST before doing any work.
"""

import pytest

from services.agent.api_client import HttpExecutionApi
from services.agent.auth import SESSION_COOKIE, Credential, CsrfFailed, check_csrf, credential_from
from tests.agent.fakes import FakeApi

COOKIES = {SESSION_COOKIE: "sess-alice", "other": "do-not-forward", "_ga": "tracking"}


def test_authorization_wins_and_is_the_only_credential():
    credential = credential_from("Bearer tok", COOKIES, "csrf")
    assert credential == Credential(authorization="Bearer tok")
    assert not credential.is_cookie


def test_the_session_cookie_is_used_when_there_is_no_authorization():
    credential = credential_from(None, COOKIES, "csrf-alice")
    assert credential.is_cookie
    assert credential.session_cookie == "sess-alice"
    assert credential.csrf_token == "csrf-alice"


def test_no_credential_means_none():
    assert credential_from(None, {"other": "x"}, "csrf") is None
    assert credential_from("", {}, None) is None


def test_the_secret_values_are_not_in_the_repr():
    text = repr(credential_from(None, COOKIES, "csrf-alice"))
    assert "sess-alice" not in text and "csrf-alice" not in text


def test_a_cookie_post_needs_the_sessions_csrf_token():
    api = FakeApi(user="alice")
    check_csrf(credential_from(None, COOKIES, "csrf-alice"), api, "POST")  # correct: no error

    with pytest.raises(CsrfFailed):
        check_csrf(credential_from(None, COOKIES, None), FakeApi(user="alice"), "POST")
    with pytest.raises(CsrfFailed):
        check_csrf(credential_from(None, COOKIES, "csrf-bob"), FakeApi(user="alice"), "POST")


def test_reads_and_bearer_requests_need_no_csrf_token():
    api = FakeApi(user="alice")
    check_csrf(credential_from(None, COOKIES, None), api, "GET")
    check_csrf(credential_from("Bearer tok", {}, None), api, "POST")
    assert api.calls == []  # not even a /v1/me lookup


def test_only_the_session_cookie_and_csrf_token_are_forwarded():
    api = HttpExecutionApi("http://api.invalid", credential_from(None, COOKIES, "csrf-alice"))
    headers = api.session.headers

    assert headers["Cookie"] == f"{SESSION_COOKIE}=sess-alice"
    assert headers["X-CSRF-Token"] == "csrf-alice"
    assert "Authorization" not in headers
    assert "do-not-forward" not in headers["Cookie"] and "tracking" not in headers["Cookie"]


def test_a_bearer_credential_is_forwarded_as_before():
    headers = HttpExecutionApi("http://api.invalid", "Bearer dev:alice").session.headers
    assert headers["Authorization"] == "Bearer dev:alice"
    assert "Cookie" not in headers


def test_the_csrf_token_comes_from_v1_me(monkeypatch):
    api = HttpExecutionApi("http://api.invalid", credential_from(None, COOKIES, "csrf-alice"))
    seen = {}

    class Response:
        status_code = 200

        def json(self):
            return {"id": "alice", "csrf_token": "csrf-alice"}

    def request(method, url, timeout, headers, **kwargs):
        seen["url"] = url
        return Response()

    monkeypatch.setattr(api.session, "request", request)
    assert api.csrf_token() == "csrf-alice"
    assert seen["url"].endswith("/v1/me")
