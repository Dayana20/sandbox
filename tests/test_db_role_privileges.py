"""
    The database roles can do exactly what their service's code needs, on real
    PostgreSQL, and nothing more.

    SQLite has no roles, so these tests run only when MIGRATION_TEST_DATABASE_URL
    points at a PostgreSQL server whose user may create databases and roles
    (CI's throwaway PostgreSQL). Each test builds its own database with the
    same SQL as infra/db/init/10-roles.sh (read from that file, so the two
    cannot drift apart), migrates it as docstore_owner, and then acts as
    docstore_app or docstore_agent through the connection's `role` setting, so
    every check uses that role's real privileges.
"""

import os
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.auth.database_connection_store import DatabaseConnectionStore
from app.auth.slack_bot import SlackBotTokens, SlackRequestError
from app.db.models import AuthSession, ProviderOAuthTransaction, SlackIdentity, SlackRequestReplay, User
from tests.test_migrations import alembic_config

ADMIN_URL = os.getenv("MIGRATION_TEST_DATABASE_URL", "")
ROLES = ("docstore_owner", "docstore_app", "docstore_agent")
INIT_SCRIPT = Path(__file__).resolve().parents[1] / "infra" / "db" / "init" / "10-roles.sh"

pytestmark = pytest.mark.skipif(
    not ADMIN_URL.startswith("postgresql"), reason="needs PostgreSQL (MIGRATION_TEST_DATABASE_URL)"
)


def schema_privileges_sql() -> list[str]:
    """The init script's second block: schema ownership and default privileges."""
    blocks = re.findall(r"<<'SQL'\n(.*?)\nSQL", INIT_SCRIPT.read_text(), re.S)
    assert len(blocks) == 2, "10-roles.sh changed shape; update this test"
    lines = [line for line in blocks[1].splitlines() if not line.strip().startswith("--")]
    return [statement.strip() for statement in " ".join(lines).split(";") if statement.strip()]


def as_role(url: URL, role: str) -> str:
    return url.update_query_dict({"options": f"-c role={role}"}).render_as_string(hide_password=False)


@pytest.fixture
def database() -> Iterator[URL]:
    """A new database set up like production, migrated to head as its owner."""
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    name = "roles_" + uuid.uuid4().hex[:12]
    with admin.connect() as connection:
        for role in ROLES:  # cluster-wide; created once, without a login, if missing
            connection.execute(text(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') "
                f"THEN CREATE ROLE {role} NOLOGIN; END IF; END $$"
            ))
        connection.execute(text(f'CREATE DATABASE "{name}" OWNER docstore_owner'))
    url = make_url(ADMIN_URL).set(database=name)
    setup = create_engine(url, isolation_level="AUTOCOMMIT")
    with setup.connect() as connection:
        for statement in schema_privileges_sql():
            connection.execute(text(statement))
    setup.dispose()
    command.upgrade(alembic_config(as_role(url, "docstore_owner")), "head")
    try:
        yield url
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def engines(database: URL) -> Iterator[dict[str, Engine]]:
    made = {role: create_engine(as_role(database, role)) for role in ("docstore_app", "docstore_agent")}
    yield made
    for engine in made.values():
        engine.dispose()


def seed_transaction(sessions: sessionmaker, user_id: str, provider: str) -> None:
    """A user with a signed-in session and one pending OAuth transaction, written as the API role."""
    now = datetime.now(UTC)
    with sessions.begin() as db:
        db.add(User(id=user_id))
        db.flush()
        identity = SlackIdentity(user_id=user_id, team_id="T1", slack_user_id=f"U-{user_id}")
        db.add(identity)
        db.flush()
        db.add(AuthSession(
            token_hash="s" * 64, user_id=user_id, slack_identity_id=identity.id,
            csrf_token_encrypted="ciphertext", expires_at=now + timedelta(hours=1),
        ))
        db.flush()
        db.add(ProviderOAuthTransaction(
            state_hash="t" * 64, user_id=user_id, session_hash="s" * 64, provider=provider,
            verifier_encrypted="ciphertext", expires_at=now + timedelta(minutes=10),
        ))


def test_the_api_role_can_clear_oauth_transactions_on_connect_and_disconnect(engines):
    sessions = sessionmaker(bind=engines["docstore_app"], expire_on_commit=False)
    seed_transaction(sessions, "alice", "dropbox")

    # Dayana's real code path for reconnect and disconnect: it deletes the
    # user's pending transactions for that provider.
    DatabaseConnectionStore(sessions).invalidate_transactions("alice", "dropbox")

    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(ProviderOAuthTransaction)) == 0


def test_the_api_role_can_prune_expired_slack_replays(engines):
    """Migration 0011's grant: the Slack bot's replay check deletes expired rows as the API role."""
    sessions = sessionmaker(bind=engines["docstore_app"], expire_on_commit=False)
    start = datetime.now(UTC).timestamp()
    SlackBotTokens(sessions, clock=lambda: start).remember("v0=first")
    with pytest.raises(SlackRequestError):  # the same signature again is a replay
        SlackBotTokens(sessions, clock=lambda: start).remember("v0=first")

    # An hour later the first row has expired; remembering a new request deletes it.
    SlackBotTokens(sessions, clock=lambda: start + 3600).remember("v0=second")

    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(SlackRequestReplay)) == 1


@pytest.mark.parametrize("table", ["workflows", "proposals", "approvals", "audit_events", "users", "auth_sessions"])
def test_the_api_role_still_cannot_delete_from_other_tables(engines, table):
    with engines["docstore_app"].begin() as connection, pytest.raises(ProgrammingError, match="permission denied"):
        connection.execute(text(f"DELETE FROM {table}"))


def test_the_api_role_cannot_change_the_schema(engines):
    with engines["docstore_app"].begin() as connection, pytest.raises(ProgrammingError, match="permission denied"):
        connection.execute(text("CREATE TABLE sneaky (id int)"))


def test_the_agent_role_reaches_only_agent_runs(engines):
    with engines["docstore_agent"].begin() as connection:
        assert connection.execute(text("SELECT count(*) FROM agent_runs")).scalar() == 0
    for table in ("workflows", "proposals", "provider_oauth_transactions"):
        with engines["docstore_agent"].begin() as connection, pytest.raises(ProgrammingError, match="permission denied"):
            connection.execute(text(f"SELECT 1 FROM {table}"))
