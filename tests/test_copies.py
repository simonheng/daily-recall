"""The copies of the database that the app makes itself: their names, and which of them it deletes."""

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from quiz.copies import CopyReason, SavedCopy, delete_old_copies, make_copy, saved_copies

TWO_IN_THE_AFTERNOON = datetime(2026, 12, 30, 14, 12, 5)

# Files that people may keep next to their database. None of them is named as the app names its copies.
NAMES_OF_OTHER_FILES = [
    "before-something.db",
    "daily_recall.before-topics.db",
    "daily_recall.before-update.db",
    "daily_recall.before-update-2026-12-30-141205 copy.db",
    "daily_recall.before-update-2026-12-30-141205.db.bak",
    "daily_recall.before-update-2026-12-30-141205.db-journal",
    "daily_recall.before-update-2026-12-30-141205-1.db",
    "daily_recall.before-update-2026-12-30-141205-old.db",
    "daily_recall.before-update-2026-02-30-141205.db",
    "daily_recall.before-update-2026-12-30.db",
    "daily_recall.before-update-unfinished.db",
    "daily_recall.before-deleting-2026-12-30-141205.db",
    "my daily_recall.before-update-2026-12-30-141205.db",
    "other.before-update-2026-12-30-141205.db",
]


@pytest.fixture
def database_file(tmp_path) -> Path:
    database_file = tmp_path / "daily_recall.db"
    with closing(sqlite3.connect(database_file)) as connection, connection:
        connection.execute("CREATE TABLE notes (text TEXT)")
        connection.execute("INSERT INTO notes VALUES ('Nineveh fell.')")
    return database_file


def fake_copy(database_file: Path, reason: str, day: int) -> Path:
    """A file named as a copy made on this day of December."""
    copy_file = database_file.with_name(f"daily_recall.{reason}-2026-12-{day:02}-141205.db")
    copy_file.write_bytes(b"a copy")
    return copy_file


def names_in(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def test_a_copy_is_named_after_the_reason_and_the_local_time(database_file):
    copy_file = make_copy(database_file, CopyReason.UPDATE, TWO_IN_THE_AFTERNOON)

    assert copy_file == database_file.with_name("daily_recall.before-update-2026-12-30-141205.db")
    with closing(sqlite3.connect(copy_file)) as connection:
        assert connection.execute("SELECT text FROM notes").fetchall() == [("Nineveh fell.",)]
    assert names_in(database_file.parent) == [copy_file.name, "daily_recall.db"]


def test_a_taken_name_gets_a_number(database_file):
    made = [make_copy(database_file, CopyReason.RESTORE, TWO_IN_THE_AFTERNOON) for _ in range(3)]

    assert [copy_file.name for copy_file in made] == [
        "daily_recall.before-restore-2026-12-30-141205.db",
        "daily_recall.before-restore-2026-12-30-141205-2.db",
        "daily_recall.before-restore-2026-12-30-141205-3.db",
    ]
    assert [copy.file for copy in saved_copies(database_file)] == made[::-1]


def test_the_saved_copies_are_listed_newest_first(database_file):
    oldest = fake_copy(database_file, "before-update", 1)
    newest = fake_copy(database_file, "before-restore", 20)
    middle = fake_copy(database_file, "before-update", 10)

    assert saved_copies(database_file) == [
        SavedCopy(newest, CopyReason.RESTORE, datetime(2026, 12, 20, 14, 12, 5)),
        SavedCopy(middle, CopyReason.UPDATE, datetime(2026, 12, 10, 14, 12, 5)),
        SavedCopy(oldest, CopyReason.UPDATE, datetime(2026, 12, 1, 14, 12, 5)),
    ]


def test_only_files_with_the_apps_own_naming_are_listed_or_deleted(database_file):
    for name in NAMES_OF_OTHER_FILES:
        database_file.with_name(name).write_bytes(b"not the app's")
    folder = database_file.with_name("daily_recall.before-update-2026-12-01-141205.db")
    folder.mkdir()
    own = [fake_copy(database_file, "before-update", day) for day in range(2, 6)]
    before = names_in(database_file.parent)

    assert [copy.file for copy in saved_copies(database_file)] == own[::-1]
    delete_old_copies(database_file, CopyReason.UPDATE, own[-1])

    assert names_in(database_file.parent) == [name for name in before if name != own[0].name]
    assert folder.is_dir()


def test_the_newest_three_of_each_reason_stay(database_file):
    updates = [fake_copy(database_file, "before-update", day) for day in range(1, 5)]
    restores = [fake_copy(database_file, "before-restore", day) for day in range(5, 9)]

    delete_old_copies(database_file, CopyReason.UPDATE, updates[-1])

    assert [copy.file for copy in saved_copies(database_file)] == restores[::-1] + updates[:0:-1]

    delete_old_copies(database_file, CopyReason.RESTORE, restores[-1])

    assert [copy.file for copy in saved_copies(database_file)] == restores[:0:-1] + updates[:0:-1]


def test_the_copy_just_made_stays_also_when_the_clock_is_wrong(database_file):
    later = [fake_copy(database_file, "before-update", day) for day in range(10, 14)]
    just_made = fake_copy(database_file, "before-update", 1)

    delete_old_copies(database_file, CopyReason.UPDATE, just_made)

    assert [copy.file for copy in saved_copies(database_file)] == [later[3], later[2], just_made]


def test_a_database_given_without_a_folder_keeps_the_copy_just_made(database_file, monkeypatch):
    monkeypatch.chdir(database_file.parent)
    later = [fake_copy(database_file, "before-update", day) for day in range(10, 14)]
    just_made = make_copy(Path("daily_recall.db"), CopyReason.UPDATE, datetime(2020, 1, 1))

    delete_old_copies(Path("daily_recall.db"), CopyReason.UPDATE, just_made)

    assert [copy.file.name for copy in saved_copies(Path("daily_recall.db"))] == [
        later[3].name,
        later[2].name,
        just_made.name,
    ]


def test_a_database_name_with_signs_is_taken_literally(tmp_path):
    database_file = tmp_path / "notes (home).sqlite"
    own = tmp_path / "notes (home).before-update-2026-12-30-141205.sqlite"
    own.write_bytes(b"a copy")
    (tmp_path / "notes (home).before-update-2026-12-30-141205xsqlite").write_bytes(b"not the app's")

    assert [copy.file for copy in saved_copies(database_file)] == [own]


def test_a_copy_that_cannot_be_deleted_is_only_logged(database_file, monkeypatch, caplog):
    copy_files = [fake_copy(database_file, "before-update", day) for day in range(1, 6)]

    def refuse(_path: Path, missing_ok: bool = False) -> None:
        raise PermissionError("not allowed")

    monkeypatch.setattr(Path, "unlink", refuse)

    delete_old_copies(database_file, CopyReason.UPDATE, copy_files[-1])

    assert all(copy_file.exists() for copy_file in copy_files)
    assert copy_files[0].name in caplog.text
    assert copy_files[1].name in caplog.text
    assert "not allowed" in caplog.text
