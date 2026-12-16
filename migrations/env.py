import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from app.core.config import settings
from app.db.models import Base

if context.config.config_file_name is not None:
    # Keep the app's loggers working when migrations run inside a process.
    fileConfig(context.config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def url() -> str:
    # In order: `alembic -x url=...` (tests), MIGRATION_DATABASE_URL (the
    # schema owner role, used by scripts/db/migrate.sh), then DATABASE_URL.
    # The running API's role cannot create tables, so production migrations
    # must use MIGRATION_DATABASE_URL.
    explicit = context.get_x_argument(as_dictionary=True).get("url")
    return explicit or os.getenv("MIGRATION_DATABASE_URL") or settings.database_url


def run_migrations_offline() -> None:
    context.configure(url=url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
