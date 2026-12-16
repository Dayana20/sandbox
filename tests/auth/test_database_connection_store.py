from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker

from app.auth.connection_store import OAuthTransaction, ProviderConnection
from app.auth.database_connection_store import DatabaseConnectionStore
from app.db.models import AuthSession, Base, ProviderConnectionRecord, SlackIdentity, User


def test_connections_and_transactions_survive_store_recreation(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)
    with sessions.begin() as db:
        db.add_all([User(id="alice"), User(id="bob")])
        db.flush()
        db.add(SlackIdentity(
            id="identity", user_id="alice", team_id="team", slack_user_id="slack"
        ))
        db.flush()
        db.add(AuthSession(
            token_hash="a" * 64, user_id="alice", slack_identity_id="identity",
            csrf_token_encrypted="encrypted-csrf", expires_at=now + timedelta(hours=1),
        ))

    store = DatabaseConnectionStore(sessions)
    connection = ProviderConnection(
        user_id="alice", provider="storage", account_id="one", account_name="Account",
        scopes=("read",), refresh_token_encrypted="encrypted-token", status="connected",
    )
    store.save_connection(connection)
    transaction = OAuthTransaction(
        state_hash="b" * 64, provider="storage", user_id="alice", session_hash="a" * 64,
        verifier_encrypted="encrypted-verifier", expires_at=now + timedelta(minutes=5),
    )
    store.create_transaction(transaction)
    store = DatabaseConnectionStore(sessions)
    assert store.get_connection("alice", "storage") == connection
    assert store.get_connection("bob", "storage") is None
    assert store.consume_transaction(transaction.state_hash, "calendar", "alice", "a" * 64, now) is None
    assert store.consume_transaction(transaction.state_hash, "storage", "bob", "a" * 64, now) is None
    assert store.consume_transaction(
        transaction.state_hash, "storage", "alice", "a" * 64, now + timedelta(minutes=6)
    ) is None
    assert store.consume_transaction(transaction.state_hash, "storage", "alice", "a" * 64, now) == transaction
    assert store.consume_transaction(transaction.state_hash, "storage", "alice", "a" * 64, now) is None
    store.save_connection(ProviderConnection(
        user_id="alice", provider="storage", account_id="two", account_name="New",
        scopes=("write",), refresh_token_encrypted="new-encrypted", status="connected",
    ))
    assert store.get_connection("alice", "storage").account_id == "two"
    with sessions.begin() as db:
        db.execute(update(ProviderConnectionRecord).where(
            ProviderConnectionRecord.user_id == "alice",
            ProviderConnectionRecord.provider == "storage",
        ).values(revoked_at=now))
    assert store.get_connection("alice", "storage") is None
    store.save_connection(connection)
    assert store.get_connection("alice", "storage") == connection
    engine.dispose()
