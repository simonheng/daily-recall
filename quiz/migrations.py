"""Bring a database made by an older version of the app up to date.

`Base.metadata.create_all()` creates missing tables but never changes existing ones, so changes to a table
that is already in use are made here. Every step checks what is still needed, which makes it safe to run on
every start: running it again, or after a crash halfway, changes only what is not done yet.

Renaming "book" to "topic" comes first and is done apart, before `create_all()`: it has to be all or nothing,
and it keeps a copy of the database from before (see `convert_books_to_topics`).
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from sqlalchemy import Connection, Engine, inspect, text

# Columns added to `cards` after the first version, with the statement that adds each one.
ADD_CARD_COLUMN_STATEMENTS = {
    "content": "ALTER TABLE cards ADD COLUMN content JSON",
    "other_source_id": "ALTER TABLE cards ADD COLUMN other_source_id INTEGER REFERENCES note_sources (id)",
    "set_aside": "ALTER TABLE cards ADD COLUMN set_aside BOOLEAN NOT NULL DEFAULT 0",
    "other_answer": "ALTER TABLE cards ADD COLUMN other_answer TEXT NOT NULL DEFAULT ''",
}
# The same for `preferences`. The default is what settings saved before the column existed get.
ADD_PREFERENCES_COLUMN_STATEMENTS = {
    "color_scheme": "ALTER TABLE preferences ADD COLUMN color_scheme VARCHAR(20) NOT NULL DEFAULT 'violet'",
}
# The same for `reviews`.
ADD_REVIEW_COLUMN_STATEMENTS = {
    "feedback": "ALTER TABLE reviews ADD COLUMN feedback TEXT NOT NULL DEFAULT ''",
}

# How long to wait while something else is writing to the database.
BUSY_TIMEOUT_SECONDS = 5.0

# The only change of a table that the first versions did not have.
RENAME_SWITCHED_OFF_KIND = """
    UPDATE preferences
    SET switched_off_kinds = replace(switched_off_kinds, '"compare_books"', '"compare_topics"')
"""
# SQLite also changes the foreign keys that pointed to `books`.
CONVERSION_STATEMENTS = (
    "ALTER TABLE books RENAME TO topics",
    "ALTER TABLE note_sources RENAME COLUMN book_id TO topic_id",
    "ALTER TABLE cards RENAME COLUMN book_id TO topic_id",
    "UPDATE cards SET kind = 'compare_topics' WHERE kind = 'compare_books'",
    RENAME_SWITCHED_OFF_KIND,
)


class ConversionError(Exception):
    """A database could not be converted. It is as it was before."""


def convert_books_to_topics(database_file: Path) -> None:
    """Rename "book" to "topic" in a database that still has it, after making a copy next to it.

    Does nothing when the database is new or converted already. Raises ConversionError when it fails; the app
    must not go on then, because it would make an empty `topics` table and look empty.
    """
    # Not the SQLAlchemy engine: with it, an ALTER TABLE stays after a rollback. Without an isolation level,
    # sqlite3 starts no transactions of its own, so our BEGIN and ROLLBACK cover all the statements.
    connection = sqlite3.connect(database_file, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
    copy_file = None
    with closing(connection):
        # A first look without a lock, so that another writer does not stop a database that needs nothing.
        if not still_says_book(table_names(connection)):
            return
        try:
            # Some builds of SQLite, such as Apple's, have this on. Then the foreign keys would keep pointing
            # to `books`.
            connection.execute("PRAGMA legacy_alter_table = OFF")
            # From here on nobody else can write, so the copy has all there is.
            connection.execute("BEGIN IMMEDIATE")
            # Looked at again, because another start may have converted it meanwhile.
            tables = table_names(connection)
            if not still_says_book(tables):
                connection.execute("ROLLBACK")
                return

            copy_file = make_copy(database_file)
            for statement in CONVERSION_STATEMENTS:
                if statement == RENAME_SWITCHED_OFF_KIND and "preferences" not in tables:
                    continue
                connection.execute(statement)
            connection.execute("COMMIT")
        except Exception as error:
            connection.rollback()
            # Docker starts a failed app again and again, which would fill the disk with copies.
            if copy_file is not None:
                copy_file.unlink(missing_ok=True)
            raise ConversionError(
                f'Could not rename "book" to "topic" in {database_file}: {error}. Nothing was changed.'
            ) from error


def table_names(connection: sqlite3.Connection) -> set[str]:
    return {name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def still_says_book(tables: set[str]) -> bool:
    return "books" in tables and "topics" not in tables


def make_copy(database_file: Path) -> Path:
    """Copy the database next to itself and return the copy, which gets its name only when it is complete.

    Call it while holding the write lock, so that no other start is making a copy at the same time.
    """
    unfinished_file = database_file.with_name(
        f"{database_file.stem}.before-topics-unfinished{database_file.suffix}"
    )
    # Left behind when a start was killed during the copy.
    remove_database_file(unfinished_file)
    try:
        copy_database(database_file, unfinished_file)
        # Chosen only now, and under the lock no other start can take it: the rename overwrites nothing.
        copy_file = unused_copy_file(database_file)
        unfinished_file.rename(copy_file)
    except Exception:
        remove_database_file(unfinished_file)
        raise
    return copy_file


def remove_database_file(database_file: Path) -> None:
    """Remove a database that nothing has open, with its journal. Either of them may be missing."""
    database_file.unlink(missing_ok=True)
    database_file.with_name(f"{database_file.name}-journal").unlink(missing_ok=True)


def copy_database(database_file: Path, copy_file: Path) -> None:
    """Copy a whole database, also what is still in its journal."""
    with closing(sqlite3.connect(database_file)) as original, closing(sqlite3.connect(copy_file)) as copy:
        original.backup(copy)


def unused_copy_file(database_file: Path) -> Path:
    """A name next to the database that no earlier copy has: x.before-topics.db, x.before-topics-2.db, ..."""
    stem, suffix = database_file.stem, database_file.suffix
    copy_file = database_file.with_name(f"{stem}.before-topics{suffix}")
    number = 2
    while copy_file.exists():
        copy_file = database_file.with_name(f"{stem}.before-topics-{number}{suffix}")
        number += 1
    return copy_file


def update_database(engine: Engine) -> None:
    """Run all updates. Expects the tables to exist (see quiz.db.init_db)."""
    with engine.begin() as connection:
        add_missing_columns(connection, "cards", ADD_CARD_COLUMN_STATEMENTS)
        add_missing_columns(connection, "preferences", ADD_PREFERENCES_COLUMN_STATEMENTS)
        add_missing_columns(connection, "reviews", ADD_REVIEW_COLUMN_STATEMENTS)
        turn_flashcards_into_free_text(connection)


def add_missing_columns(
    connection: Connection, table_name: str, add_column_statements: dict[str, str]
) -> None:
    existing_columns = {column["name"] for column in inspect(connection).get_columns(table_name)}
    for column_name, add_column_statement in add_column_statements.items():
        if column_name not in existing_columns:
            connection.execute(text(add_column_statement))


def turn_flashcards_into_free_text(connection: Connection) -> None:
    """Flashcards no longer exist. A free-text card has the same fields, so only the kind changes."""
    connection.execute(text("UPDATE cards SET kind = 'free_text' WHERE kind = 'flashcard'"))
