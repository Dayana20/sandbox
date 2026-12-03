"""Database adapter for provider transactions and encrypted connections."""

from collections.abc import Callable
from datetime import UTC, datetime

import requests
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from app.auth.connection_store import OAuthTransaction, ProviderConnection
from app.auth.crypto import TokenCipher
from app.auth.errors import (
    ProviderNotConnected,
    ProviderReauthRequired,
    ProviderRevocationPending,
    ProviderTransactionInvalidated,
    Unauthenticated,
)
from app.core.config import settings
from app.db.models import (
    AuthSession,
    ProviderConnectionRecord,
    ProviderLifecycle,
    ProviderOAuthTransaction,
    User,
    utcnow,
)
from app.errors import ProviderError, StorageNotConfiguredError


class DatabaseConnectionStore:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    @staticmethod
    def _lock_lifecycle(db: Session, user_id: str, provider: str) -> ProviderLifecycle:
        values = {"user_id": user_id, "provider": provider, "generation": 0}
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            db.execute(pg_insert(ProviderLifecycle).values(**values).on_conflict_do_nothing())
        elif dialect == "sqlite":
            db.execute(sqlite_insert(ProviderLifecycle).values(**values).on_conflict_do_nothing())
        else:
            raise RuntimeError("Unsupported database for connection storage.")
        return db.execute(
            update(ProviderLifecycle).where(
                ProviderLifecycle.user_id == user_id, ProviderLifecycle.provider == provider,
            ).values(generation=ProviderLifecycle.generation).returning(ProviderLifecycle)
        ).scalar_one()

    @staticmethod
    def _pending(db: Session, user_id: str, provider: str) -> bool:
        return db.scalar(select(ProviderConnectionRecord.id).where(
            ProviderConnectionRecord.user_id == user_id,
            ProviderConnectionRecord.provider == provider,
            ProviderConnectionRecord.status == "revocation_pending",
        )) is not None

    def lifecycle_generation(self, user_id: str, provider: str) -> int:
        with self._sessions.begin() as db:
            lifecycle = self._lock_lifecycle(db, user_id, provider)
            if self._pending(db, user_id, provider):
                raise ProviderRevocationPending()
            return lifecycle.generation

    def refresh_calendar_access(self, user_id: str) -> str:
        if not settings.google_client_id or not settings.google_client_secret:
            raise StorageNotConfiguredError("Google Calendar OAuth is not configured.")
        rejected = False
        access_token: str | None = None
        with self._sessions.begin() as db:
            self._lock_lifecycle(db, user_id, "calendar")
            row = db.scalar(
                select(ProviderConnectionRecord)
                .where(
                    ProviderConnectionRecord.user_id == user_id,
                    ProviderConnectionRecord.provider == "calendar",
                    ProviderConnectionRecord.revoked_at.is_(None),
                )
                .with_for_update()
            )
            if row is None:
                raise ProviderNotConnected()
            if row.status != "connected":
                raise ProviderReauthRequired()
            refresh = TokenCipher().decrypt(row.credentials_encrypted, user_id)
            try:
                response = requests.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": refresh,
                        "client_id": settings.google_client_id,
                        "client_secret": settings.google_client_secret,
                    },
                    timeout=15,
                    allow_redirects=False,
                )
                data = response.json()
            except (requests.RequestException, ValueError):
                raise ProviderError("Calendar token refresh failed.") from None
            if not isinstance(data, dict):
                raise ProviderError("Calendar token refresh failed.")
            if response.status_code == 400 and data.get("error") == "invalid_grant":
                row.status = "reauth_required"
                row.updated_at = utcnow()
                rejected = True
            elif response.status_code != 200:
                raise ProviderError("Calendar token refresh failed.")
            else:
                token = data.get("access_token")
                replacement = data.get("refresh_token")
                if not isinstance(token, str) or not token or (
                    replacement is not None and (not isinstance(replacement, str) or not replacement)
                ):
                    raise ProviderError("Calendar token refresh returned invalid credentials.")
                if replacement is not None:
                    row.credentials_encrypted = TokenCipher().encrypt(replacement, user_id)
                    row.updated_at = utcnow()
                access_token = token
        if rejected:
            raise ProviderReauthRequired()
        if access_token is None:
            raise ProviderError("Calendar token refresh failed.")
        return access_token

    def create_transaction(
        self, transaction: OAuthTransaction, expected_generation: int | None = None
    ) -> None:
        with self._sessions.begin() as db:
            lifecycle = self._lock_lifecycle(db, transaction.user_id, transaction.provider)
            if self._pending(db, transaction.user_id, transaction.provider):
                raise ProviderRevocationPending()
            if expected_generation is not None and lifecycle.generation != expected_generation:
                raise ProviderTransactionInvalidated()
            db.add(ProviderOAuthTransaction(
                state_hash=transaction.state_hash,
                provider=transaction.provider,
                user_id=transaction.user_id,
                session_hash=transaction.session_hash,
                verifier_encrypted=transaction.verifier_encrypted,
                expires_at=transaction.expires_at,
                nonce_hash=transaction.nonce_hash,
            ))

    def consume_transaction(
        self, state_hash: str, provider: str, user_id: str, session_hash: str, now: datetime
    ) -> OAuthTransaction | None:
        with self._sessions.begin() as db:
            row = db.execute(
                update(ProviderOAuthTransaction)
                .where(
                    ProviderOAuthTransaction.state_hash == state_hash,
                    ProviderOAuthTransaction.provider == provider,
                    ProviderOAuthTransaction.user_id == user_id,
                    ProviderOAuthTransaction.session_hash == session_hash,
                    ProviderOAuthTransaction.expires_at > now,
                    ProviderOAuthTransaction.consumed_at.is_(None),
                )
                .values(consumed_at=now)
                .returning(ProviderOAuthTransaction)
            ).scalar_one_or_none()
            if row is None:
                return None
            expires_at = row.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=now.tzinfo)
            return OAuthTransaction(
                state_hash=row.state_hash, provider=row.provider, user_id=row.user_id,
                session_hash=row.session_hash, verifier_encrypted=row.verifier_encrypted,
                expires_at=expires_at, nonce_hash=row.nonce_hash,
            )

    def save_connection(self, connection: ProviderConnection) -> None:
        with self._sessions.begin() as db:
            self._save_connection(db, connection)

    def save_connection_for_session(
        self, connection: ProviderConnection, session_hash: str,
        transaction: OAuthTransaction | None = None,
    ) -> bool:
        with self._sessions.begin() as db:
            if transaction is not None:
                self._lock_lifecycle(db, connection.user_id, connection.provider)
                if self._pending(db, connection.user_id, connection.provider):
                    return False
                row = db.execute(
                    update(ProviderOAuthTransaction).where(
                        ProviderOAuthTransaction.state_hash == transaction.state_hash,
                        ProviderOAuthTransaction.user_id == connection.user_id,
                        ProviderOAuthTransaction.provider == connection.provider,
                        ProviderOAuthTransaction.session_hash == session_hash,
                        ProviderOAuthTransaction.consumed_at.is_not(None),
                        ProviderOAuthTransaction.expires_at > utcnow(),
                    ).values(consumed_at=ProviderOAuthTransaction.consumed_at)
                    .returning(ProviderOAuthTransaction.state_hash)
                ).scalar_one_or_none()
                if row is None:
                    return False
            session = db.execute(
                update(AuthSession).where(
                    AuthSession.token_hash == session_hash,
                    AuthSession.user_id == connection.user_id,
                    AuthSession.revoked_at.is_(None),
                ).values(revoked_at=AuthSession.revoked_at).returning(AuthSession)
            ).scalar_one_or_none()
            if session is None:
                raise Unauthenticated()
            expiry = session.expires_at
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=UTC)
            user = db.get(User, connection.user_id)
            if expiry <= datetime.now(UTC) or user is None or user.disabled_at is not None:
                raise Unauthenticated()
            self._save_connection(db, connection)
            if transaction is not None:
                db.execute(delete(ProviderOAuthTransaction).where(
                    ProviderOAuthTransaction.state_hash == transaction.state_hash
                ))
            return True

    def save_connection_from_transaction(
        self, connection: ProviderConnection, transaction: OAuthTransaction
    ) -> bool:
        return self.save_connection_for_session(connection, transaction.session_hash, transaction)

    def invalidate_transactions(self, user_id: str, provider: str) -> None:
        with self._sessions.begin() as db:
            self._lock_lifecycle(db, user_id, provider)
            db.execute(delete(ProviderOAuthTransaction).where(
                ProviderOAuthTransaction.user_id == user_id,
                ProviderOAuthTransaction.provider == provider,
            ))

    def begin_disconnect(
        self, user_id: str, provider: str, local_only: bool
    ) -> tuple[str, int]:
        with self._sessions.begin() as db:
            lifecycle = self._lock_lifecycle(db, user_id, provider)
            lifecycle.generation += 1
            db.execute(delete(ProviderOAuthTransaction).where(
                ProviderOAuthTransaction.user_id == user_id,
                ProviderOAuthTransaction.provider == provider,
            ))
            row = db.scalar(select(ProviderConnectionRecord).where(
                ProviderConnectionRecord.user_id == user_id,
                ProviderConnectionRecord.provider == provider,
            ).with_for_update())
            if row is None or row.status == "disconnected":
                return "not_connected", lifecycle.generation
            row.revoked_at = utcnow()
            row.updated_at = utcnow()
            if local_only:
                row.status = "disconnected"
                row.credentials_encrypted = ""
                return "disconnected", lifecycle.generation
            row.status = "revocation_pending"
            return "revocation_pending", lifecycle.generation

    def retry_revocation(
        self, user_id: str, provider: str, generation: int,
        revoke: Callable[[ProviderConnection], None],
    ) -> bool:
        # The pending state is committed before the provider call. This lock prevents
        # reconnects and simultaneous retries until the outcome has been persisted.
        with self._sessions.begin() as db:
            lifecycle = self._lock_lifecycle(db, user_id, provider)
            if lifecycle.generation != generation:
                return False
            row = db.scalar(select(ProviderConnectionRecord).where(
                ProviderConnectionRecord.user_id == user_id,
                ProviderConnectionRecord.provider == provider,
            ).with_for_update())
            if row is None:
                return False
            if row.status != "revocation_pending":
                return row.status == "disconnected"
            revoke(ProviderConnection(
                user_id=row.user_id, provider=row.provider, account_id=row.account_id,
                account_name=row.account_name, scopes=tuple(row.scopes),
                refresh_token_encrypted=row.credentials_encrypted, status=row.status,
            ))
            row.credentials_encrypted = ""
            row.status = "disconnected"
            row.updated_at = utcnow()
            return True

    def revocation_pending(self, user_id: str, provider: str) -> bool:
        with self._sessions() as db:
            return self._pending(db, user_id, provider)

    @staticmethod
    def _save_connection(db: Session, connection: ProviderConnection) -> None:
        dialect = db.get_bind().dialect.name
        values = {
                "user_id": connection.user_id, "provider": connection.provider,
                "account_id": connection.account_id, "account_name": connection.account_name,
                "scopes": list(connection.scopes),
                "credentials_encrypted": connection.refresh_token_encrypted,
                "status": connection.status, "revoked_at": None,
            }
        update_values = {**values, "updated_at": utcnow()}
        if dialect == "postgresql":
            statement = pg_insert(ProviderConnectionRecord).values(**values).on_conflict_do_update(
                index_elements=["user_id", "provider"], set_=update_values
            )
            db.execute(statement)
        elif dialect == "sqlite":
            sqlite_statement = sqlite_insert(ProviderConnectionRecord).values(
                **values
            ).on_conflict_do_update(index_elements=["user_id", "provider"], set_=update_values)
            db.execute(sqlite_statement)
        else:
            raise RuntimeError("Unsupported database for connection storage.")

    def get_connection(self, user_id: str, provider: str) -> ProviderConnection | None:
        with self._sessions() as db:
            row = db.scalar(select(ProviderConnectionRecord).where(
                ProviderConnectionRecord.user_id == user_id,
                ProviderConnectionRecord.provider == provider,
                ProviderConnectionRecord.revoked_at.is_(None),
            ))
            if row is None:
                return None
            return ProviderConnection(
                user_id=row.user_id, provider=row.provider, account_id=row.account_id,
                account_name=row.account_name, scopes=tuple(row.scopes),
                refresh_token_encrypted=row.credentials_encrypted, status=row.status,
            )
