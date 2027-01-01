"""Bring a database made by an older version of the app up to date.

`Base.metadata.create_all()` creates missing tables but never changes existing ones, so changes to a table
that is already in use are made here. Every step checks what is still needed, which makes it safe to run on
every start: running it again changes nothing.

The database has a number, DATABASE_VERSION. It only says whether a copy has to be made before the steps run,
so a forgotten number breaks nothing. All of an update happens, or nothing (see `update_database`).

The oldest database it updates is one of the first published version.
"""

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


class UpdateError(Exception):
    """A database could not be copied or updated. Nothing was changed."""


def database_version(connection: Connection) -> int:
    return connection.exec_driver_sql("PRAGMA user_version").scalar_one()


def update_database(engine: Engine, database_file: Path | None) -> None:
    """Create missing tables and columns and give the database its number, all or nothing. A database that has
    tables and a lower number is copied first; `database_file` is None for one in memory, which is not.

    Raises UpdateError when the copy or the update fails. Then nothing is changed, and the app must not go on.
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
        raise UpdateError(
            f"Could not update {database_file or 'the database'}: {error}. Nothing was changed."
        ) from error
    if copy_file is not None:
        delete_old_copies(database_file, CopyReason.UPDATE, just_made=copy_file)


def run_update_steps(connection: Connection) -> None:
    add_missing_columns(connection, "topics", ADD_TOPIC_COLUMN_STATEMENTS)
    add_missing_columns(connection, "cards", ADD_CARD_COLUMN_STATEMENTS)
    add_missing_columns(connection, "note_sources", ADD_NOTE_SOURCE_COLUMN_STATEMENTS)
    add_missing_columns(connection, "preferences", ADD_PREFERENCES_COLUMN_STATEMENTS)
    add_missing_columns(connection, "reviews", ADD_REVIEW_COLUMN_STATEMENTS)


def add_missing_columns(
    connection: Connection, table_name: str, add_column_statements: dict[str, str]
) -> None:
    existing_columns = {column["name"] for column in inspect(connection).get_columns(table_name)}
    for column_name, add_column_statement in add_column_statements.items():
        if column_name not in existing_columns:
            connection.execute(text(add_column_statement))
