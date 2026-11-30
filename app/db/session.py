import functools
from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings


@functools.cache
def get_engine() -> Engine:
    # One engine (and connection pool) per process. Created lazily so that
    # importing the app never opens a database connection.
    return create_engine(settings.database_url, pool_pre_ping=True)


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
