"""Authlib request validation for the native CLI authorization flow."""

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from authlib.oauth2.rfc6749 import AuthorizationServer
from authlib.oauth2.rfc6749.errors import InvalidRequestError
from authlib.oauth2.rfc6749.grants import AuthorizationCodeGrant
from authlib.oauth2.rfc6749.requests import OAuth2Payload, OAuth2Request

from app.auth.cli_pkce import S256CodeChallenge, valid_cli_redirect_uri

CLIENT_ID = "syncflow-cli"


class CliPayload(OAuth2Payload):
    def __init__(self, pairs: Iterable[tuple[str, str]]) -> None:
        self._datalist: defaultdict[str, list[str]] = defaultdict(list)
        for key, value in pairs:
            self._datalist[key].append(value)

    @property
    def datalist(self) -> defaultdict[str, list[str]]:
        return self._datalist

    @property
    def data(self) -> dict[str, str]:
        return {key: values[0] for key, values in self._datalist.items()}


class CliRequest(OAuth2Request):
    def __init__(self, method: str, uri: str, pairs: Iterable[tuple[str, str]]) -> None:
        super().__init__(method, uri)
        self.payload = CliPayload(pairs)

    @property
    def form(self) -> dict[str, str]:
        return self.payload.data


class CliClient:
    def check_redirect_uri(self, redirect_uri: str) -> bool:
        return valid_cli_redirect_uri(redirect_uri)

    def get_default_redirect_uri(self) -> None:
        return None

    def check_response_type(self, response_type: str) -> bool:
        return response_type == "code"


class CliAuthorizationGrant(AuthorizationCodeGrant):
    pass


class CliAuthorizationServer(AuthorizationServer):
    def __init__(self) -> None:
        super().__init__(scopes_supported=[])
        self.register_grant(CliAuthorizationGrant, [S256CodeChallenge()])

    def create_oauth2_request(self, request: CliRequest) -> CliRequest:
        return request

    def query_client(self, client_id: str) -> CliClient | None:
        return CliClient() if client_id == CLIENT_ID else None

    def validate_requested_scope(self, scope: str | None) -> None:
        if scope:
            raise InvalidRequestError("Scopes are not supported.")


def validate_authorization_request(
    pairs: Iterable[tuple[str, str]], uri: str
) -> Any:
    request = CliRequest("GET", uri, pairs)
    if not request.payload.state or len(request.payload.state) > 256:
        raise InvalidRequestError("A state parameter is required.")
    return CliAuthorizationServer().get_consent_grant(request)
