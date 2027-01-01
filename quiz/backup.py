"""The backup: one file with the whole database, downloaded in Settings and restored there.

A file is checked on a copy in a temporary folder, never next to the database, and checking changes nothing in
the app. Restoring replaces the rows of the app's database in one transaction. The database file itself is
never swapped, because open connections would go on writing to the old one.
"""

import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from pydantic import TypeAdapter
from sqlalchemy import Column, Engine, func, select
from sqlalchemy.orm import Session

from quiz.copies import CopyReason, delete_old_copies, make_copy
from quiz.db import init_db, make_engine, make_session_factory
from quiz.generation.job import cards_are_being_made, mark_interrupted_sources_failed
from quiz.migrations import DATABASE_VERSION
from quiz.models import ACTIVE_CARDS, Base, Card, DailyQuiz, Preferences, Review, Topic

MAX_BACKUP_BYTES = 200 * 1024 * 1024
# How long a restore waits while something else is writing to the database.
BUSY_TIMEOUT_SECONDS = 5.0
# What every SQLite database starts with.
SQLITE_FIRST_BYTES = b"SQLite format 3\x00"
TABLES_OF_EVERY_VERSION = {"topics", "note_sources", "cards", "reviews", "study_days"}
# What the pages take each JSON column to hold.
JSON_SHAPES = {
    Topic.__table__.c.categories: TypeAdapter(list[str]),
    DailyQuiz.__table__.c.card_ids: TypeAdapter(list[int]),
    Preferences.__table__.c.switched_off_kinds: TypeAdapter(list[str]),
    Card.__table__.c.choices: TypeAdapter(list[str]),
    Card.__table__.c.content: TypeAdapter(dict),
}

NOT_A_BACKUP_MESSAGE = "This file is not a backup of Daily Recall."
TOO_BIG_MESSAGE = "This file is too big to be a backup of Daily Recall."
TOO_NEW_MESSAGE = "This backup is from a newer version of Daily Recall. Update the app first."
DAMAGED_MESSAGE = "This backup is damaged and can't be used."
BUSY_MESSAGE = "Your notes are being read or cards are being made. Wait until that is done, then try again."


class BackupError(Exception):
    """A backup can't be used or restored. The message is for the user, and nothing was changed."""


@dataclass(frozen=True)
class DataSummary:
    """How much is in a database, to choose between two."""

    topics: int
    cards: int  # Counted as on the Topics page.
    answers: int
    last_answer_at: datetime | None


@dataclass
class CheckedBackup:
    """A backup that can be restored, waiting for the user to say so."""

    token: str  # Only the confirmation page has it, so no other website can restore.
    folder: TemporaryDirectory  # Removed after the restore, or when the app shuts down.
    database_file: Path  # In the folder, brought up to date.
    summary: DataSummary
    is_restored: bool = False


def backup_file_name(today: date) -> str:
    return f"daily-recall-backup-{today.isoformat()}.db"


def summarize(db: Session) -> DataSummary:
    return DataSummary(
        topics=db.scalar(select(func.count(Topic.id))),
        cards=db.scalar(select(func.count(Card.id)).where(*ACTIVE_CARDS)),
        answers=db.scalar(select(func.count(Review.id))),
        last_answer_at=db.scalar(select(func.max(Review.reviewed_at))),
    )


# --- Checking --------------------------------------------------------------------------------------------


def check_backup(backup: BinaryIO) -> CheckedBackup:
    """Check an uploaded file or a copy, and bring it up to date. Raises BackupError."""
    folder = TemporaryDirectory()
    database_file = Path(folder.name) / "backup.db"
    try:
        save_backup(backup, database_file)
        refuse_another_kind_of_file(database_file)
        refuse_unusable_database(database_file)
        summary = update_and_read(database_file)
    except BackupError:
        folder.cleanup()
        raise
    except Exception as error:
        folder.cleanup()
        raise check_failure(error) from error
    return CheckedBackup(secrets.token_urlsafe(), folder, database_file, summary)


def save_backup(backup: BinaryIO, database_file: Path) -> None:
    size = 0
    with database_file.open("wb") as saved_file:
        while piece := backup.read(1024 * 1024):
            size += len(piece)
            if size > MAX_BACKUP_BYTES:
                raise BackupError(TOO_BIG_MESSAGE)
            saved_file.write(piece)


def refuse_another_kind_of_file(database_file: Path) -> None:
    # An empty file would pass SQLite's own check.
    with database_file.open("rb") as file:
        if file.read(len(SQLITE_FIRST_BYTES)) != SQLITE_FIRST_BYTES:
            raise BackupError(NOT_A_BACKUP_MESSAGE)


def refuse_unusable_database(database_file: Path) -> None:
    """Refuse a database that is damaged, of something else, or from a newer version."""
    with closing(sqlite3.connect(database_file)) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise BackupError(DAMAGED_MESSAGE)

        # The app has no triggers, views or virtual tables, and they would run code of the file.
        has_code = connection.execute(
            "SELECT 1 FROM sqlite_master "
            "WHERE type IN ('trigger', 'view') OR sql LIKE 'CREATE VIRTUAL TABLE%'"
        ).fetchone()
        if not table_names(connection) >= TABLES_OF_EVERY_VERSION or has_code:
            raise BackupError(NOT_A_BACKUP_MESSAGE)

        if connection.execute("PRAGMA user_version").fetchone()[0] > DATABASE_VERSION:
            raise BackupError(TOO_NEW_MESSAGE)


def table_names(connection: sqlite3.Connection) -> set[str]:
    return {name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def update_and_read(database_file: Path) -> DataSummary:
    engine = make_engine(f"sqlite:///{database_file}")
    try:
        # The same updates as at a normal start. The copies they make go with the folder.
        init_db(engine)
        session_factory = make_session_factory(engine)
        # Nobody would go on with notes that were being made when the backup was made.
        mark_interrupted_sources_failed(session_factory)
        read_every_value(engine)
        with session_factory() as db:
            return summarize(db)
    finally:
        engine.dispose()


def read_every_value(engine: Engine) -> None:
    """Refuse a value of the wrong type. One of them, such as in the settings, could break every page."""
    with engine.connect() as connection:
        for table in Base.metadata.sorted_tables:
            # A wrong date or wrong JSON raises an error here.
            for row in connection.execute(select(table)):
                for column, value in zip(table.columns, row, strict=True):
                    if not fits_column(value, column):
                        raise BackupError(DAMAGED_MESSAGE)


def fits_column(value: object, column: Column) -> bool:
    if value is None:
        return column.nullable
    if column in JSON_SHAPES:
        # Raises an error, as a wrong date does, when the value has another shape.
        JSON_SHAPES[column].validate_python(value, strict=True)
        return True
    return isinstance(value, column.type.python_type)


def check_failure(error: Exception) -> BackupError:
    """What an error during the check means: trouble on this device, or a damaged file."""
    device_error = device_error_behind(error)
    if device_error is None:
        return BackupError(DAMAGED_MESSAGE)
    return restore_failure(device_error)


def device_error_behind(error: BaseException | None) -> BaseException | None:
    """The full disk or other trouble on this device behind an error. None when the file is at fault."""
    while error is not None:
        sqlite_error = getattr(error, "sqlite_errorname", "")
        if isinstance(error, OSError) or sqlite_error.startswith(("SQLITE_FULL", "SQLITE_IOERR")):
            return error
        # SQLAlchemy keeps SQLite's own error in `orig`.
        error = getattr(error, "orig", None) or error.__cause__
    return None


def restore_failure(reason: BaseException) -> BackupError:
    return BackupError(f"The backup could not be restored: {reason}. Nothing was changed.")


# --- Restoring -------------------------------------------------------------------------------------------


def restore_backup(backup: CheckedBackup, database_file: Path) -> None:
    """Replace everything in the app's database with the backup, after making a copy of what is there.

    Raises BackupError when that fails or can't be done now. Then nothing is changed.
    """
    try:
        copy_file = copy_and_replace(database_file, backup.database_file)
    except BackupError:
        raise
    except Exception as error:
        raise restore_failure(error) from error
    delete_old_copies(database_file, CopyReason.RESTORE, just_made=copy_file)


def copy_and_replace(database_file: Path, backup_database_file: Path) -> Path:
    """Copy the database and replace its rows, in one transaction. Returns the copy."""
    # sqlite3 itself, to attach the backup. Without an isolation level it starts no transactions of its own,
    # and closing the connection without a COMMIT undoes everything.
    connection = sqlite3.connect(database_file, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
    with closing(connection):
        connection.execute("ATTACH DATABASE ? AS backup", (str(backup_database_file),))
        # From here on nobody else can save, so the copy has all there is.
        connection.execute("BEGIN IMMEDIATE")
        # Not the status in the database: the job of notes that were just deleted is still running, and would
        # add cards to them when the backup brings them back.
        if cards_are_being_made():
            raise BackupError(BUSY_MESSAGE)

        copy_file = make_copy(database_file, CopyReason.RESTORE, datetime.now())
        try:
            replace_all_rows(connection)
            connection.execute("COMMIT")
        except Exception:
            copy_file.unlink(missing_ok=True)
            raise
    return copy_file


def replace_all_rows(connection: sqlite3.Connection) -> None:
    """Only values come in from the backup, never its structure. A new table in models.py is included by
    itself.
    """
    for table in Base.metadata.sorted_tables:
        columns = ", ".join(column.name for column in table.columns)
        connection.execute(f"DELETE FROM main.{table.name}")
        connection.execute(
            f"INSERT INTO main.{table.name} ({columns}) SELECT {columns} FROM backup.{table.name}"
        )
