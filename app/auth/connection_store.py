"""Persistence contract for user-scoped provider connections."""

import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Protocol

from app.auth.errors import ProviderRevocationPending, ProviderTransactionInvalidated


@dataclass(frozen=True)
class OAuthTransaction:
    state_hash: str
    provider: str
    user_id: str
    session_hash: str
    verifier_encrypted: str = field(repr=False)
    expires_at: datetime
    nonce_hash: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ProviderConnection:
    user_id: str
    provider: str
    account_id: str
    account_name: str
    scopes: tuple[str, ...]
    refresh_token_encrypted: str = field(repr=False)
    status: str


class ConnectionStore(Protocol):
    """Adapters must scope every lookup and atomically consume OAuth state."""
    def lifecycle_generation(self, user_id: str, provider: str) -> int: ...

    def create_transaction(
        self, transaction: OAuthTransaction, expected_generation: int | None = None
    ) -> None: ...

    def consume_transaction(
        self, state_hash: str, provider: str, user_id: str, session_hash: str, now: datetime
    ) -> OAuthTransaction | None:
        """Atomically consume only a matching, unexpired transaction."""
        ...

    def save_connection(self, connection: ProviderConnection) -> None:
        """Atomically upsert the user's connection for this provider."""
        ...

    def save_connection_from_transaction(
        self, connection: ProviderConnection, transaction: OAuthTransaction
    ) -> bool:
        """Save only while the consumed authorization is still valid."""
        ...

    def invalidate_transactions(self, user_id: str, provider: str) -> None:
        """Invalidate pending and already-consumed authorizations."""
        ...

    def begin_disconnect(
        self, user_id: str, provider: str, local_only: bool
    ) -> tuple[str, int]: ...

    def retry_revocation(
        self, user_id: str, provider: str, generation: int,
        revoke: Callable[[ProviderConnection], None],
    ) -> bool: ...

    def revocation_pending(self, user_id: str, provider: str) -> bool: ...

    def get_connection(self, user_id: str, provider: str) -> ProviderConnection | None: ...


class LocalConnectionStore:
    """Single-process, nonpersistent adapter for local testing only."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._transactions: dict[str, OAuthTransaction] = {}
        self._consumed_transactions: dict[str, OAuthTransaction] = {}
        self._connections: dict[tuple[str, str], ProviderConnection] = {}
        self._generations: dict[tuple[str, str], int] = {}

    def lifecycle_generation(self, user_id: str, provider: str) -> int:
        with self._lock:
            connection = self._connections.get((user_id, provider))
            if connection is not None and connection.status == "revocation_pending":
                raise ProviderRevocationPending()
            return self._generations.get((user_id, provider), 0)

    def create_transaction(
        self, transaction: OAuthTransaction, expected_generation: int | None = None
    ) -> None:
        with self._lock:
            key = (transaction.user_id, transaction.provider)
            connection = self._connections.get(key)
            if connection is not None and connection.status == "revocation_pending":
                raise ProviderRevocationPending()
            if expected_generation is not None and expected_generation != self._generations.get(key, 0):
                raise ProviderTransactionInvalidated()
            now = datetime.now(UTC)
            self._transactions = {
                key: value for key, value in self._transactions.items() if value.expires_at > now
            }
            self._consumed_transactions = {
                key: value for key, value in self._consumed_transactions.items()
                if value.expires_at > now
            }
            if (
                transaction.state_hash in self._transactions
                or transaction.state_hash in self._consumed_transactions
            ):
                raise ValueError("OAuth transaction already exists.")
            self._transactions[transaction.state_hash] = transaction

    def consume_transaction(
        self, state_hash: str, provider: str, user_id: str, session_hash: str, now: datetime
    ) -> OAuthTransaction | None:
        with self._lock:
            transaction = self._transactions.get(state_hash)
            if (
                transaction is None
                or transaction.provider != provider
                or transaction.user_id != user_id
                or transaction.session_hash != session_hash
                or transaction.expires_at <= now
            ):
                return None
            self._consumed_transactions[state_hash] = transaction
            return self._transactions.pop(state_hash)

    def save_connection(self, connection: ProviderConnection) -> None:
        with self._lock:
            self._connections[(connection.user_id, connection.provider)] = connection

    def save_connection_from_transaction(
        self, connection: ProviderConnection, transaction: OAuthTransaction
    ) -> bool:
        with self._lock:
            if (
                self._consumed_transactions.get(transaction.state_hash) != transaction
                or transaction.user_id != connection.user_id
                or transaction.provider != connection.provider
                or transaction.expires_at <= datetime.now(UTC)
            ):
                return False
            self._connections[(connection.user_id, connection.provider)] = connection
            del self._consumed_transactions[transaction.state_hash]
            return True

    def invalidate_transactions(self, user_id: str, provider: str) -> None:
        with self._lock:
            self._invalidate_transactions(user_id, provider)

    def _invalidate_transactions(self, user_id: str, provider: str) -> None:
        self._transactions = {
            key: value for key, value in self._transactions.items()
            if (value.user_id, value.provider) != (user_id, provider)
        }
        self._consumed_transactions = {
            key: value for key, value in self._consumed_transactions.items()
            if (value.user_id, value.provider) != (user_id, provider)
        }

    def begin_disconnect(
        self, user_id: str, provider: str, local_only: bool
    ) -> tuple[str, int]:
        with self._lock:
            key = (user_id, provider)
            self._generations[key] = self._generations.get(key, 0) + 1
            generation = self._generations[key]
            self._invalidate_transactions(user_id, provider)
            connection = self._connections.get(key)
            if connection is None or connection.status == "disconnected":
                return "not_connected", generation
            if local_only:
                self._connections[key] = replace(
                    connection, status="disconnected", refresh_token_encrypted=""
                )
                return "disconnected", generation
            self._connections[key] = replace(connection, status="revocation_pending")
            return "revocation_pending", generation

    def retry_revocation(
        self, user_id: str, provider: str, generation: int,
        revoke: Callable[[ProviderConnection], None],
    ) -> bool:
        with self._lock:
            key = (user_id, provider)
            if self._generations.get(key, 0) != generation:
                return False
            connection = self._connections.get(key)
            if connection is None:
                return False
            if connection.status != "revocation_pending":
                return connection.status == "disconnected"
            revoke(connection)
            self._connections[key] = replace(
                connection, status="disconnected", refresh_token_encrypted=""
            )
            return True

    def revocation_pending(self, user_id: str, provider: str) -> bool:
        with self._lock:
            connection = self._connections.get((user_id, provider))
            return connection is not None and connection.status == "revocation_pending"

    def get_connection(self, user_id: str, provider: str) -> ProviderConnection | None:
        with self._lock:
            connection = self._connections.get((user_id, provider))
            return connection if connection is not None and connection.status not in (
                "revocation_pending", "disconnected"
            ) else None
