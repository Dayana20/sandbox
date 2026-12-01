"""Persistence contract for user-scoped provider connections."""

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol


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
    def create_transaction(self, transaction: OAuthTransaction) -> None: ...

    def consume_transaction(
        self, state_hash: str, provider: str, user_id: str, session_hash: str, now: datetime
    ) -> OAuthTransaction | None:
        """Atomically consume only a matching, unexpired transaction."""
        ...

    def save_connection(self, connection: ProviderConnection) -> None:
        """Atomically upsert the user's connection for this provider."""
        ...

    def get_connection(self, user_id: str, provider: str) -> ProviderConnection | None: ...


class LocalConnectionStore:
    """Single-process, nonpersistent adapter for local testing only."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._transactions: dict[str, OAuthTransaction] = {}
        self._connections: dict[tuple[str, str], ProviderConnection] = {}

    def create_transaction(self, transaction: OAuthTransaction) -> None:
        with self._lock:
            now = datetime.now(UTC)
            self._transactions = {
                key: value for key, value in self._transactions.items() if value.expires_at > now
            }
            if transaction.state_hash in self._transactions:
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
            return self._transactions.pop(state_hash)

    def save_connection(self, connection: ProviderConnection) -> None:
        with self._lock:
            self._connections[(connection.user_id, connection.provider)] = connection

    def get_connection(self, user_id: str, provider: str) -> ProviderConnection | None:
        with self._lock:
            return self._connections.get((user_id, provider))
