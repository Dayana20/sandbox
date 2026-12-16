from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    AuthSession,
    Base,
    ProviderConnectionRecord,
    ProviderOAuthTransaction,
    SlackIdentity,
    User,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_identity_unique_per_workspace_and_user(db):
    db.add_all([User(id="alice"), User(id="bob")])
    db.flush()
    db.add(SlackIdentity(id="identity-a", user_id="alice", team_id="team", slack_user_id="slack"))
    db.commit()
    db.add(SlackIdentity(id="identity-b", user_id="bob", team_id="team", slack_user_id="slack"))
    with pytest.raises(IntegrityError):
        db.commit()


def test_session_and_transaction_cannot_cross_users(db):
    db.add_all([User(id="alice"), User(id="bob")])
    db.flush()
    db.add(SlackIdentity(id="identity-a", user_id="alice", team_id="team", slack_user_id="alice"))
    db.flush()
    expires = datetime.now(UTC) + timedelta(hours=1)
    db.add(AuthSession(
        token_hash="a" * 64, user_id="bob", slack_identity_id="identity-a",
        csrf_token_encrypted="encrypted", expires_at=expires,
    ))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()

    db.add_all([User(id="alice"), User(id="bob")])
    db.flush()
    db.add(SlackIdentity(id="identity-a", user_id="alice", team_id="team", slack_user_id="alice"))
    db.flush()
    db.add(AuthSession(
        token_hash="a" * 64, user_id="alice", slack_identity_id="identity-a",
        csrf_token_encrypted="encrypted", expires_at=expires,
    ))
    db.flush()
    db.add(ProviderOAuthTransaction(
        state_hash="b" * 64, user_id="bob", session_hash="a" * 64, provider="storage",
        verifier_encrypted="encrypted", expires_at=expires,
    ))
    with pytest.raises(IntegrityError):
        db.flush()


def test_connections_are_unique_for_each_user_and_provider(db):
    db.add_all([User(id="alice"), User(id="bob")])
    db.flush()

    def connection(user_id, record_id):
        return ProviderConnectionRecord(
            id=record_id, user_id=user_id, provider="storage", account_id="account",
            account_name="Account", scopes=["read"], credentials_encrypted="encrypted",
            status="connected",
        )

    db.add_all([connection("alice", "one"), connection("bob", "two")])
    db.commit()
    db.add(connection("alice", "three"))
    with pytest.raises(IntegrityError):
        db.commit()
