"""Database engine and session helpers."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from quiz.migrations import convert_books_to_topics, update_database


def make_engine(database_url: str) -> Engine:
    if database_url.startswith("sqlite:///"):
        database_file = Path(database_url.removeprefix("sqlite:///"))
        database_file.parent.mkdir(parents=True, exist_ok=True)
    # Background generation threads share the engine, so allow use across threads.
    return create_engine(database_url, connect_args={"check_same_thread": False})


def database_file_of(engine: Engine) -> Path | None:
    """The file of the database, or None for one in memory."""
    database = engine.url.database
    if not database or database == ":memory:":
        return None
    return Path(database)


def init_db(engine: Engine) -> None:
    """Create missing tables and bring an existing database up to date. Safe to call on every start."""
    database_file = database_file_of(engine)
    # Before update_database, which would make an empty `topics` table that is in the way of renaming `books`.
    # A new database has no file yet.
    if database_file is not None and database_file.is_file():
        convert_books_to_topics(database_file)
    update_database(engine, database_file)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """A session that commits on success and rolls back on error."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
