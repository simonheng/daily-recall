"""Reading and changing a database file, as the tests of updates, backups and token counts need it."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from sqlalchemy.orm import Session

from quiz.db import init_db, make_engine, make_session_factory


def start(database_file: Path) -> None:
    """What a start of the app does with the database: make it, or bring it up to date."""
    engine = make_engine(f"sqlite:///{database_file}")
    try:
        init_db(engine)
    finally:
        engine.dispose()


@contextmanager
def open_database(database_file: Path) -> Iterator[Session]:
    """A session on the database as it is, without an update."""
    engine = make_engine(f"sqlite:///{database_file}")
    try:
        with make_session_factory(engine)() as db:
            yield db
    finally:
        engine.dispose()


def run_sql(database_file: Path, *statements: str) -> None:
    with closing(sqlite3.connect(database_file)) as connection, connection:
        for statement in statements:
            connection.execute(statement)


def rows_of(database_file: Path) -> dict[str, list[dict]]:
    """Every row of every table, by column name: an updated table has its new columns in another place."""
    with closing(sqlite3.connect(database_file)) as connection:
        connection.row_factory = sqlite3.Row
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        return {
            name: [dict(row) for row in connection.execute(f"SELECT * FROM {name} ORDER BY rowid")]
            for (name,) in tables
        }
