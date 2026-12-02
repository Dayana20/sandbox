import secrets

from fastapi import HTTPException, Request

from app.auth.connection_store import ConnectionStore, OAuthTransaction, ProviderConnection
from app.auth.crypto import hash_state
from app.auth.slack import SESSION_COOKIE


def require_csrf(request: Request, csrf_token: str) -> None:
    supplied = request.headers.get("X-CSRF-Token", "")
    if not secrets.compare_digest(supplied.encode("utf-8"), csrf_token.encode("utf-8")):
        raise HTTPException(403, "Invalid CSRF token.")


def session_hash(request: Request) -> str:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Sign in required.")
    return hash_state(token)


def save_provider_connection(
    request: Request, connection: ProviderConnection, transaction: OAuthTransaction | None = None
) -> None:
    if request.app.state.local_auth_database or request.app.state.production_slack_sign_in:
        from app.auth.database_connection_store import DatabaseConnectionStore

        database_store: DatabaseConnectionStore = request.app.state.user_connection_store
        saved = database_store.save_connection_for_session(
            connection, session_hash(request), transaction
        )
    else:
        store: ConnectionStore = request.app.state.user_connection_store
        if transaction is None:
            store.save_connection(connection)
            saved = True
        else:
            saved = store.save_connection_from_transaction(connection, transaction)
    if not saved:
        raise HTTPException(400, "Invalid or expired provider transaction.")
