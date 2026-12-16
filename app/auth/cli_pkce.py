"""Validation primitives for the native CLI authorization flow."""

import re
from typing import Any

from authlib.oauth2.rfc6749.errors import InvalidRequestError
from authlib.oauth2.rfc7636 import CodeChallenge


_LOOPBACK_REDIRECT = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/callback")
_S256_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]")
_CODE_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")


def valid_cli_redirect_uri(uri: str) -> bool:
    match = _LOOPBACK_REDIRECT.fullmatch(uri)
    return match is not None and int(match.group(1)) <= 65535


class S256CodeChallenge(CodeChallenge):
    """Require S256 on authorization and token requests."""

    SUPPORTED_CODE_CHALLENGE_METHOD = ["S256"]
    CODE_CHALLENGE_METHODS = {"S256": CodeChallenge.CODE_CHALLENGE_METHODS["S256"]}

    def __init__(self) -> None:
        super().__init__(required=True)

    def validate_code_challenge(self, grant: Any, redirect_uri: str) -> None:
        data = grant.request.payload.data
        if data.get("code_challenge_method") != "S256":
            raise InvalidRequestError("S256 code challenge is required.")
        challenge = data.get("code_challenge")
        if not isinstance(challenge, str) or not _S256_CHALLENGE.fullmatch(challenge):
            raise InvalidRequestError("Invalid S256 code challenge.")
        super().validate_code_challenge(grant, redirect_uri)

    def validate_code_verifier(self, grant: Any, result: Any) -> None:
        request = grant.request
        if len(request.payload.datalist.get("code_verifier", [])) != 1:
            raise InvalidRequestError("Exactly one code verifier is required.")
        verifier = request.form.get("code_verifier")
        if not isinstance(verifier, str) or not _CODE_VERIFIER.fullmatch(verifier):
            raise InvalidRequestError("Invalid code verifier.")
        code = request.authorization_code
        if self.get_authorization_code_challenge_method(code) != "S256":
            raise InvalidRequestError("S256 code challenge is required.")
        super().validate_code_verifier(grant, result)
