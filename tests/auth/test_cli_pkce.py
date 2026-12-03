from types import SimpleNamespace

import pytest
from authlib.oauth2.rfc6749.errors import InvalidGrantError, InvalidRequestError, OAuth2Error

from app.auth.cli_oauth_protocol import validate_authorization_request
from app.auth.cli_pkce import S256CodeChallenge, valid_cli_redirect_uri

VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


@pytest.mark.parametrize("uri", [
    "http://127.0.0.1:1/callback",
    "http://127.0.0.1:65535/callback",
])
def test_loopback_redirect_accepts_valid_port(uri):
    assert valid_cli_redirect_uri(uri)


@pytest.mark.parametrize("uri", [
    "http://127.0.0.1/callback",
    "http://127.0.0.1:0/callback",
    "http://127.0.0.1:65536/callback",
    "http://127.0.0.1:0123/callback",
    "https://127.0.0.1:1234/callback",
    "http://localhost:1234/callback",
    "http://127.0.0.1.evil.example:1234/callback",
    "http://127.0.0.1@evil.example:1234/callback",
    "http://127.0.0.1:1234/callback?x=1",
    "http://127.0.0.1:1234/callback#fragment",
    "http://127.0.0.1:1234/callback/",
    "http://127.0.0.1:1234/callback\n",
])
def test_loopback_redirect_rejects_unsafe_uri(uri):
    assert not valid_cli_redirect_uri(uri)


def authorization_grant(challenge=CHALLENGE, method="S256", duplicates=False):
    data = {"code_challenge": challenge, "code_challenge_method": method}
    datalist = {key: [value] for key, value in data.items() if value is not None}
    if duplicates:
        datalist["code_challenge"] = [challenge, challenge]
    return SimpleNamespace(request=SimpleNamespace(
        payload=SimpleNamespace(data=data, datalist=datalist)
    ))


@pytest.mark.parametrize(("challenge", "method"), [
    (None, None),
    (CHALLENGE, None),
    (CHALLENGE, "plain"),
    (None, "S256"),
    ("x" * 42, "S256"),
    ("x" * 43, "S256"),
])
def test_authorization_requires_canonical_s256(challenge, method):
    with pytest.raises(InvalidRequestError):
        S256CodeChallenge().validate_code_challenge(
            authorization_grant(challenge, method), ""
        )


def test_authorization_rejects_duplicate_challenge():
    with pytest.raises(InvalidRequestError):
        S256CodeChallenge().validate_code_challenge(
            authorization_grant(duplicates=True), ""
        )


def test_authorization_rejects_duplicate_method():
    grant = authorization_grant()
    grant.request.payload.datalist["code_challenge_method"] = ["S256", "S256"]
    with pytest.raises(InvalidRequestError):
        S256CodeChallenge().validate_code_challenge(grant, "")


def test_s256_exchange_uses_authlib_verification():
    extension = S256CodeChallenge()
    extension.validate_code_challenge(authorization_grant(), "")
    code = SimpleNamespace(code_challenge=CHALLENGE, code_challenge_method="S256")
    request = SimpleNamespace(
        form={"code_verifier": VERIFIER}, auth_method="none", authorization_code=code,
        payload=SimpleNamespace(datalist={"code_verifier": [VERIFIER]}),
    )
    grant = SimpleNamespace(request=request)
    extension.validate_code_verifier(grant, None)
    request.form.clear()
    with pytest.raises(InvalidRequestError):
        extension.validate_code_verifier(grant, None)
    request.form["code_verifier"] = "a" * 43
    with pytest.raises(InvalidGrantError):
        extension.validate_code_verifier(grant, None)
    code.code_challenge_method = "plain"
    with pytest.raises(InvalidRequestError):
        extension.validate_code_verifier(grant, None)


@pytest.mark.parametrize("verifiers", [
    [],
    [VERIFIER, VERIFIER],
    [VERIFIER + "\n"],
    ["a" * 42],
    ["a" * 129],
])
def test_s256_exchange_rejects_duplicate_or_malformed_verifiers(verifiers):
    code = SimpleNamespace(code_challenge=CHALLENGE, code_challenge_method="S256")
    request = SimpleNamespace(
        form={"code_verifier": verifiers[0]} if verifiers else {},
        auth_method="none",
        authorization_code=code,
        payload=SimpleNamespace(datalist={"code_verifier": verifiers}),
    )
    with pytest.raises(InvalidRequestError):
        S256CodeChallenge().validate_code_verifier(SimpleNamespace(request=request), None)


def test_authlib_validates_real_cli_authorization_request():
    pairs = [
        ("client_id", "syncflow-cli"),
        ("response_type", "code"),
        ("redirect_uri", "http://127.0.0.1:12345/callback"),
        ("state", "unpredictable-client-state"),
        ("code_challenge", CHALLENGE),
        ("code_challenge_method", "S256"),
    ]
    grant = validate_authorization_request(pairs, "https://service.example/v1/auth/cli/authorize")
    assert grant.request.payload.redirect_uri == "http://127.0.0.1:12345/callback"


@pytest.mark.parametrize("change", [
    ("client_id", "other"),
    ("response_type", "token"),
    ("redirect_uri", "http://127.0.0.1.evil.example:12345/callback"),
    ("state", ""),
    ("code_challenge_method", "plain"),
    ("scope", "admin"),
])
def test_authlib_rejects_invalid_cli_authorization_requests(change):
    values = {
        "client_id": "syncflow-cli", "response_type": "code",
        "redirect_uri": "http://127.0.0.1:12345/callback", "state": "state",
        "code_challenge": CHALLENGE, "code_challenge_method": "S256",
    }
    values[change[0]] = change[1]
    with pytest.raises(OAuth2Error):
        validate_authorization_request(values.items(), "https://service.example/authorize")


def test_authlib_rejects_duplicate_oauth_parameters():
    pairs = [
        ("client_id", "syncflow-cli"), ("response_type", "code"),
        ("redirect_uri", "http://127.0.0.1:12345/callback"),
        ("state", "first"), ("state", "second"),
        ("code_challenge", CHALLENGE), ("code_challenge_method", "S256"),
    ]
    with pytest.raises(OAuth2Error):
        validate_authorization_request(pairs, "https://service.example/authorize")
