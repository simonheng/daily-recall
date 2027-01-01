"""Bring a database made by an older version of the app up to date.

`Base.metadata.create_all()` creates missing tables but never changes existing ones, so changes to a table
that is already in use are made here. Every step checks what is still needed, which makes it safe to run on
every start: running it again changes nothing.

The database has a number, DATABASE_VERSION. It only says whether a copy has to be made before the steps run,
so a forgotten number breaks nothing. All of an update happens, or nothing (see `update_database`).

Renaming "book" to "topic" comes first and is done apart, before `create_all()`: it has to be all or nothing
too, and it keeps a copy of its own (see `convert_books_to_topics`).
"""

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection, Engine, inspect, text

from quiz.copies import CopyReason, delete_old_copies, make_copy
from quiz.models import Base

# The number of the tables of now. Raise it by 1 with every change to the tables, or to rows that are there,
# and with a new kind of card, which an older app can't read.
# SQLite keeps it in the file (PRAGMA user_version). 0 is a database from before the numbers.
DATABASE_VERSION = 6

# Columns added to `topics` after the first version, with the statement that adds each one.
ADD_TOPIC_COLUMN_STATEMENTS = {
    "categories": "ALTER TABLE topics ADD COLUMN categories JSON NOT NULL DEFAULT '[]'",
    "years_error": "ALTER TABLE topics ADD COLUMN years_error TEXT NOT NULL DEFAULT ''",
}
# The same for `cards`.
ADD_CARD_COLUMN_STATEMENTS = {
    "content": "ALTER TABLE cards ADD COLUMN content JSON",
    "other_source_id": "ALTER TABLE cards ADD COLUMN other_source_id INTEGER REFERENCES note_sources (id)",
    "set_aside": "ALTER TABLE cards ADD COLUMN set_aside BOOLEAN NOT NULL DEFAULT 0",
    "other_answer": "ALTER TABLE cards ADD COLUMN other_answer TEXT NOT NULL DEFAULT ''",
    "ai_chosen": "ALTER TABLE cards ADD COLUMN ai_chosen BOOLEAN NOT NULL DEFAULT 0",
    "explanation": "ALTER TABLE cards ADD COLUMN explanation TEXT NOT NULL DEFAULT ''",
    "web_url": "ALTER TABLE cards ADD COLUMN web_url TEXT NOT NULL DEFAULT ''",
    "web_title": "ALTER TABLE cards ADD COLUMN web_title TEXT NOT NULL DEFAULT ''",
}
# The same for `note_sources`.
ADD_NOTE_SOURCE_COLUMN_STATEMENTS = {
    "ai_chosen": "ALTER TABLE note_sources ADD COLUMN ai_chosen BOOLEAN NOT NULL DEFAULT 0",
    "nothing_left": "ALTER TABLE note_sources ADD COLUMN nothing_left BOOLEAN NOT NULL DEFAULT 0",
    "timeline_status": "ALTER TABLE note_sources ADD COLUMN timeline_status VARCHAR(20) NOT NULL DEFAULT ''",
    "timeline_error": "ALTER TABLE note_sources ADD COLUMN timeline_error TEXT NOT NULL DEFAULT ''",
}
# The same for `preferences`. The default is what settings saved before the column existed get.
ADD_PREFERENCES_COLUMN_STATEMENTS = {
    "color_scheme": "ALTER TABLE preferences ADD COLUMN color_scheme VARCHAR(20) NOT NULL DEFAULT 'violet'",
    "ai_chosen_on": "ALTER TABLE preferences ADD COLUMN ai_chosen_on BOOLEAN NOT NULL DEFAULT 1",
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
    """A database could not be converted or updated. What failed changed nothing."""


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

            copy_file = make_copy(database_file, "before-topics")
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


def database_version(connection: Connection) -> int:
    return connection.exec_driver_sql("PRAGMA user_version").scalar_one()


def update_database(engine: Engine, database_file: Path | None) -> None:
    """Create missing tables and columns and give the database its number, all or nothing. A database that has
    tables and a lower number is copied first; `database_file` is None for one in memory, which is not.

    Raises ConversionError when the copy or the update fails. Then this update has changed nothing, and the
    app must not go on.
    """
    copy_file = None
    try:
        with engine.begin() as connection:
            # Before the first look, so that of two starts at once only one makes a copy. And only after a
            # BEGIN of our own does a rollback also undo ALTER TABLE and CREATE TABLE.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            is_older = database_version(connection) < DATABASE_VERSION
            # A new database has no tables yet, and nothing to copy.
            if is_older and database_file is not None and inspect(connection).get_table_names():
                copy_file = make_copy(database_file, CopyReason.UPDATE, datetime.now())
            Base.metadata.create_all(connection)
            run_update_steps(connection)
            if is_older:
                connection.exec_driver_sql(f"PRAGMA user_version = {DATABASE_VERSION}")
    except Exception as error:
        # Docker starts a failed app again and again, which would fill the disk with copies.
        if copy_file is not None:
            copy_file.unlink(missing_ok=True)
        raise ConversionError(
            # Not "nothing was changed": a database that said "book" is renamed by then.
            f"Could not update {database_file or 'the database'}: {error}. This update was undone."
        ) from error
    if copy_file is not None:
        delete_old_copies(database_file, CopyReason.UPDATE, just_made=copy_file)


def run_update_steps(connection: Connection) -> None:
    add_missing_columns(connection, "topics", ADD_TOPIC_COLUMN_STATEMENTS)
    add_missing_columns(connection, "cards", ADD_CARD_COLUMN_STATEMENTS)
    add_missing_columns(connection, "note_sources", ADD_NOTE_SOURCE_COLUMN_STATEMENTS)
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
