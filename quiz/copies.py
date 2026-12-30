"""Copies of the database, next to it: making them, and deleting the old ones.

People keep files of their own next to the database. So only a file whose whole name is one the app gives its
copies is listed or deleted.
"""

import logging
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

logger = logging.getLogger(__name__)

# How many copies stay of each reason.
KEPT_COPIES = 3

# The local time in the name of a copy.
TIME_IN_NAME = "%Y-%m-%d-%H%M%S"


class CopyReason(StrEnum):
    """Why the app made a copy, as its name says."""

    UPDATE = "before-update"
    RESTORE = "before-restore"


@dataclass(frozen=True)
class SavedCopy:
    file: Path
    reason: CopyReason
    made_at: datetime  # local time, read from the name


def copy_database(database_file: Path, copy_file: Path) -> None:
    """Copy a whole database, also what is still in its journal."""
    with closing(sqlite3.connect(database_file)) as original, closing(sqlite3.connect(copy_file)) as copy:
        original.backup(copy)


def remove_database_file(database_file: Path) -> None:
    """Remove a database that nothing has open, with its journal. Either of them may be missing."""
    database_file.unlink(missing_ok=True)
    database_file.with_name(f"{database_file.name}-journal").unlink(missing_ok=True)


def unused_copy_file(database_file: Path, label: str) -> Path:
    """A name next to the database that no earlier copy has: x.<label>.db, x.<label>-2.db, ..."""
    stem, suffix = database_file.stem, database_file.suffix
    copy_file = database_file.with_name(f"{stem}.{label}{suffix}")
    number = 2
    while copy_file.exists():
        copy_file = database_file.with_name(f"{stem}.{label}-{number}{suffix}")
        number += 1
    return copy_file


def make_copy(database_file: Path, label: str, made_at: datetime | None = None) -> Path:
    """Copy the database next to itself and return the copy, which gets its name only when it is complete.
    With `made_at` the name also says when.

    Call it while holding the write lock, so that no other start is making a copy at the same time.
    """
    unfinished_file = database_file.with_name(
        f"{database_file.stem}.{label}-unfinished{database_file.suffix}"
    )
    # Left behind when a start was killed during the copy.
    remove_database_file(unfinished_file)
    try:
        copy_database(database_file, unfinished_file)
        if made_at is not None:
            label = f"{label}-{made_at.strftime(TIME_IN_NAME)}"
        # Chosen only now, and under the lock no other start can take it: the rename overwrites nothing.
        copy_file = unused_copy_file(database_file, label)
        unfinished_file.rename(copy_file)
    except Exception:
        remove_database_file(unfinished_file)
        raise
    return copy_file


def saved_copies(database_file: Path) -> list[SavedCopy]:
    """The copies the app made of this database before an update or a restore, newest first."""
    reasons = "|".join(CopyReason)
    own_name = re.compile(
        rf"{re.escape(database_file.stem)}\.(?P<reason>{reasons})"
        r"-(?P<made_at>[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{6})"
        # A second copy of the same second gets -2, the next one -3.
        r"(?:-(?P<number>[2-9]|[1-9][0-9]+))?"
        rf"{re.escape(database_file.suffix)}"
    )
    found = []
    for file in database_file.parent.iterdir():
        name = own_name.fullmatch(file.name)
        if name is None or not file.is_file():
            continue
        try:
            made_at = datetime.strptime(name["made_at"], TIME_IN_NAME)
        except ValueError:  # not a real date, such as 30 February
            continue
        saved_copy = SavedCopy(file, CopyReason(name["reason"]), made_at)
        found.append((made_at, int(name["number"] or 1), saved_copy))
    found.sort(key=lambda entry: entry[:2], reverse=True)
    return [saved_copy for _, _, saved_copy in found]


def delete_old_copies(database_file: Path, reason: CopyReason, just_made: Path) -> None:
    """Keep the newest KEPT_COPIES copies of this reason. `just_made` is one of them whatever its name says,
    because the clock may be wrong. A copy that can't be deleted is only logged.
    """
    earlier_copies = [
        copy.file
        for copy in saved_copies(database_file)
        if copy.reason == reason and copy.file.name != just_made.name
    ]
    for copy_file in earlier_copies[KEPT_COPIES - 1 :]:
        try:
            copy_file.unlink(missing_ok=True)
        except OSError as error:
            logger.warning("Could not delete the old copy %s: %s", copy_file, error)
