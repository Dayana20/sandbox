import functools
from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings


@functools.cache
def get_engine() -> Engine:
    # One engine (and connection pool) per process. Created lazily so that
    # importing the app never opens a database connection.
    url = settings.database_url
    if url.startswith("sqlite"):
        return create_engine(url, pool_pre_ping=True)
    # PostgreSQL: a bounded pool, and timeouts so a slow or unreachable
    # database fails the request quickly instead of piling up connections.
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_recycle=1800,
        connect_args={
            "connect_timeout": settings.db_connect_timeout_seconds,
            "options": f"-c statement_timeout={settings.db_statement_timeout_ms}",
            "application_name": "docstore-api",
        },
    )


@functools.cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """
        One session per request. Services commit at each durable point
        themselves (a step finished, a proposal created), so a crash midway
        leaves the last committed state, never half a row.
    """
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.close()
