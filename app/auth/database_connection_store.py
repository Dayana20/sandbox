"""Database adapter for provider transactions and encrypted connections."""

from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from app.auth.connection_store import OAuthTransaction, ProviderConnection
from app.auth.errors import Unauthenticated
from app.db.models import AuthSession, ProviderConnectionRecord, ProviderOAuthTransaction, User, utcnow


class DatabaseConnectionStore:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def create_transaction(self, transaction: OAuthTransaction) -> None:
        with self._sessions.begin() as db:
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
        self, connection: ProviderConnection, session_hash: str
    ) -> None:
        with self._sessions.begin() as db:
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
