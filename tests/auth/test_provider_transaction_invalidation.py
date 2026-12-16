from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.auth.connection_store import LocalConnectionStore, OAuthTransaction, ProviderConnection
from app.auth.database_connection_store import DatabaseConnectionStore
from app.auth.errors import ProviderRevocationPending, ProviderTransactionInvalidated
from app.auth.provider_disconnect import RevocationFailed
from app.db.models import AuthSession, Base, SlackIdentity, User


@pytest.fixture(params=["local", "database"])
def store(request, tmp_path):
    if request.param == "local":
        yield LocalConnectionStore()
        return
    engine = create_engine(f"sqlite:///{tmp_path / 'transactions.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions.begin() as db:
        db.add_all([User(id="alice"), User(id="bob")])
        db.flush()
        db.add_all([
            SlackIdentity(id="identity-a", user_id="alice", team_id="team", slack_user_id="a"),
            SlackIdentity(id="identity-b", user_id="bob", team_id="team", slack_user_id="b"),
        ])
        db.flush()
        db.add_all([
            AuthSession(
                token_hash=user * 64, user_id=owner, slack_identity_id=identity,
                csrf_token_encrypted="encrypted", expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
            for user, owner, identity in (("a", "alice", "identity-a"), ("b", "bob", "identity-b"))
        ])
    yield DatabaseConnectionStore(sessions)
    engine.dispose()


def transaction(user: str, provider: str, state: str) -> OAuthTransaction:
    return OAuthTransaction(
        state_hash=state * 64, provider=provider, user_id=user,
        session_hash=("a" if user == "alice" else "b") * 64,
        verifier_encrypted="encrypted", expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


def connection(user: str, provider: str) -> ProviderConnection:
    return ProviderConnection(
        user_id=user, provider=provider, account_id="account", account_name="Account",
        scopes=("read",), refresh_token_encrypted="encrypted", status="connected",
    )


@pytest.mark.parametrize("provider", ["storage", "calendar", "issues"])
def test_invalidation_blocks_consumed_and_pending_callbacks_but_not_other_users(store, provider):
    consumed = transaction("alice", provider, "c")
    pending = transaction("alice", provider, "d")
    other_user = transaction("bob", provider, "e")
    for item in (consumed, pending, other_user):
        store.create_transaction(item)
    now = datetime.now(UTC)
    assert store.consume_transaction(
        consumed.state_hash, provider, "alice", consumed.session_hash, now
    ) == consumed

    store.invalidate_transactions("alice", provider)

    assert not store.save_connection_from_transaction(connection("alice", provider), consumed)
    assert store.get_connection("alice", provider) is None
    assert store.consume_transaction(
        pending.state_hash, provider, "alice", pending.session_hash, now
    ) is None
    assert store.consume_transaction(
        other_user.state_hash, provider, "bob", other_user.session_hash, now
    ) == other_user
    assert store.save_connection_from_transaction(connection("bob", provider), other_user)
    assert not store.save_connection_from_transaction(connection("bob", provider), other_user)


@pytest.mark.parametrize("provider", ["storage", "issues"])
def test_disconnect_retains_for_retry_then_erases_and_allows_reconnect(store, provider):
    store.save_connection(connection("alice", provider))
    store.save_connection(connection("bob", provider))
    consumed = transaction("alice", provider, "c")
    pending = transaction("alice", provider, "d")
    generation = store.lifecycle_generation("alice", provider)
    store.create_transaction(consumed, generation)
    store.create_transaction(pending, generation)
    assert store.consume_transaction(
        consumed.state_hash, provider, "alice", consumed.session_hash, datetime.now(UTC)
    ) == consumed

    status, revocation_generation = store.begin_disconnect("alice", provider, local_only=False)
    assert status == "revocation_pending"
    assert store.get_connection("alice", provider) is None
    assert store.get_connection("bob", provider) == connection("bob", provider)
    assert not store.save_connection_from_transaction(connection("alice", provider), consumed)
    assert store.consume_transaction(
        pending.state_hash, provider, "alice", pending.session_hash, datetime.now(UTC)
    ) is None
    with pytest.raises(ProviderRevocationPending):
        store.lifecycle_generation("alice", provider)
    def fail(_):
        raise RevocationFailed()

    with pytest.raises(RevocationFailed):
        store.retry_revocation("alice", provider, revocation_generation, fail)
    assert store.revocation_pending("alice", provider)
    received = []
    assert store.retry_revocation("alice", provider, revocation_generation, received.append)
    assert received[0].refresh_token_encrypted == "encrypted"
    assert not store.revocation_pending("alice", provider)
    assert store.begin_disconnect("alice", provider, local_only=False)[0] == "not_connected"
    with pytest.raises(ProviderTransactionInvalidated):
        store.create_transaction(transaction("alice", provider, "f"), generation)
    new = transaction("alice", provider, "f")
    store.create_transaction(new, store.lifecycle_generation("alice", provider))
    assert store.consume_transaction(
        new.state_hash, provider, "alice", new.session_hash, datetime.now(UTC)
    ) == new
    assert store.save_connection_from_transaction(connection("alice", provider), new)


def test_calendar_disconnect_erases_without_revocation(store):
    store.save_connection(connection("alice", "calendar"))
    assert store.begin_disconnect("alice", "calendar", local_only=True)[0] == "disconnected"
    assert store.get_connection("alice", "calendar") is None
    assert not store.revocation_pending("alice", "calendar")


def test_stale_retry_cannot_revoke_a_new_connection(store):
    store.save_connection(connection("alice", "storage"))
    _, first = store.begin_disconnect("alice", "storage", False)
    _, second = store.begin_disconnect("alice", "storage", False)
    assert not store.retry_revocation("alice", "storage", first, lambda _: pytest.fail())
    assert store.retry_revocation("alice", "storage", second, lambda _: None)
    new = transaction("alice", "storage", "f")
    store.create_transaction(new, store.lifecycle_generation("alice", "storage"))
    assert store.consume_transaction(
        new.state_hash, new.provider, new.user_id, new.session_hash, datetime.now(UTC)
    ) == new
    assert store.save_connection_from_transaction(connection("alice", "storage"), new)
    _, third = store.begin_disconnect("alice", "storage", False)
    assert not store.retry_revocation("alice", "storage", second, lambda _: pytest.fail())
    assert store.retry_revocation("alice", "storage", third, lambda _: None)
