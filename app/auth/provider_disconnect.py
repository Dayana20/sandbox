"""User-scoped local disconnect and provider revocation orchestration."""

from collections.abc import Callable

from fastapi import HTTPException, Request, Response

from app.auth.connection_store import ConnectionStore, ProviderConnection
from app.auth.crypto import CryptoError
from app.auth.deps import CurrentUser
from app.auth.errors import ProviderDisconnectSuperseded


class RevocationFailed(Exception):
    """The provider did not confirm revocation."""


def disconnect(
    request: Request,
    response: Response,
    user: CurrentUser,
    provider: str,
    revoke: Callable[[ProviderConnection], None] | None,
) -> dict[str, str]:
    store: ConnectionStore = request.app.state.user_connection_store
    response.headers["Cache-Control"] = "no-store"
    status, generation = store.begin_disconnect(user.id, provider, local_only=revoke is None)
    if status == "revocation_pending":
        if revoke is None:
            raise RuntimeError("Missing provider revocation handler.")
        try:
            completed = store.retry_revocation(user.id, provider, generation, revoke)
        except (RevocationFailed, CryptoError):
            raise HTTPException(
                502,
                "Provider revocation was not confirmed. Local access is blocked; retry disconnect.",
                headers={"Cache-Control": "no-store"},
            ) from None
        if not completed:
            raise ProviderDisconnectSuperseded()
        status = "disconnected"
    if provider == "calendar":
        return {
            "status": status,
            "provider_revocation": "manual",
            "message": "Google access was not revoked; remove it in your Google account settings.",
        }
    return {"status": status, "provider_revocation": "confirmed" if status == "disconnected" else "not_needed"}
