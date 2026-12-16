from alembic import command
from sqlalchemy import create_engine, text

from tests.test_migrations import alembic_config


def test_upgrade_preserves_0005_connection(tmp_path):
    url = f"sqlite:///{tmp_path / 'upgrade.db'}"
    config = alembic_config(url)
    engine = create_engine(url)
    command.upgrade(config, "0005")
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO users (id, created_at) VALUES ('user-1', CURRENT_TIMESTAMP)"
        ))
        connection.execute(text(
            "INSERT INTO provider_connections "
            "(id, user_id, provider, account_id, account_name, scopes, "
            "credentials_encrypted, status, created_at, updated_at) VALUES "
            "('conn-1', 'user-1', 'storage', 'account', 'name', '[]', "
            "'ciphertext', 'connected', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ))
    command.upgrade(config, "head")
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT credentials_encrypted, revoked_at FROM provider_connections WHERE id = 'conn-1'"
        )).one()
    assert row == ("ciphertext", None)
    engine.dispose()
