"""
    The Alembic migrations build exactly the schema the models describe, and
    downgrade cleanly. Runs on SQLite here; CI also runs them on PostgreSQL.
"""

import os
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.db.models import Base

ROOT = Path(__file__).resolve().parents[1]


def alembic_config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.cmd_opts = type("Opts", (), {"x": [f"url={url}"]})()
    return config


def database_url(tmp_path: Path) -> str:
    # MIGRATION_TEST_DATABASE_URL points CI at a throwaway PostgreSQL.
    return os.getenv("MIGRATION_TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'migrate.db'}"


def test_upgrade_matches_the_models_and_downgrade_removes_them(tmp_path):
    url = database_url(tmp_path)
    config = alembic_config(url)
    engine = create_engine(url)

    command.upgrade(config, "head")
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert differences == []

    command.downgrade(config, "base")
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    engine.dispose()


def test_upgrade_on_a_populated_database_keeps_data_and_is_repeatable(tmp_path):
    from sqlalchemy.orm import Session

    from app.db.models import User

    url = database_url(tmp_path)
    config = alembic_config(url)
    engine = create_engine(url)
    command.upgrade(config, "head")
    with Session(engine) as session:
        session.add(User(id="existing-user"))
        session.commit()

    # A second upgrade (e.g. a re-run deploy step) changes nothing.
    command.upgrade(config, "head")

    with Session(engine) as session:
        assert session.get(User, "existing-user") is not None
    command.downgrade(config, "base")
    engine.dispose()
