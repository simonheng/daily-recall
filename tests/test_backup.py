"""Checking a backup and putting it in place of the app's data."""

import errno
import io
import shutil
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import JSON, select

from quiz import backup, copies
from quiz.backup import BackupError, DataSummary, check_backup, restore_backup, summarize
from quiz.copies import CopyReason, saved_copies
from quiz.db import init_db, make_engine, make_session_factory
from quiz.generation.job import INTERRUPTED_MESSAGE
from quiz.migrations import DATABASE_VERSION
from quiz.models import (
    Base,
    Card,
    ModelRole,
    NoteSource,
    Preferences,
    Rating,
    Review,
    SourceStatus,
    StudyDay,
    TimelineEntry,
    TimelineStatus,
    Topic,
)
from quiz.token_counts import add_tokens
from tests.factories import make_ai_chosen_card, make_card, make_source, make_topic
from tests.old_databases import (
    BACK_TO_VERSION_1,
    BACK_TO_VERSION_3,
    BACK_TO_VERSION_4,
    BEFORE_THE_WEB_SEARCH,
    FIRST_VERSION_ROWS,
    FIRST_VERSION_TABLES,
)

ANSWERED_AT = datetime(2026, 12, 3, 8, 0)

NOT_A_BACKUP = "This file is not a backup of Daily Recall."
DAMAGED = "This backup is damaged and can't be used."
TOO_NEW = "This backup is from a newer version of Daily Recall. Update the app first."

# What can be wrong with a file, as changes to a good backup.
WRONG_CHANGES = {
    "a newer version": ([f"PRAGMA user_version = {DATABASE_VERSION + 1}"], TOO_NEW),
    "no table of reviews": (["DROP TABLE reviews"], NOT_A_BACKUP),
    "a trigger": (
        ["CREATE TRIGGER sneaky AFTER INSERT ON reviews BEGIN DELETE FROM cards; END"],
        NOT_A_BACKUP,
    ),
    "a view": (["CREATE VIEW sneaky AS SELECT * FROM cards"], NOT_A_BACKUP),
    "a virtual table": (["CREATE VIRTUAL TABLE sneaky USING fts5(words)"], NOT_A_BACKUP),
    "a text in a number": (["UPDATE preferences SET questions_per_day = 'ten'"], DAMAGED),
    "a text in a date": (["UPDATE cards SET due = 'tomorrow'"], DAMAGED),
    "a number in a date": (["UPDATE study_days SET day = 5"], DAMAGED),
    "a text in JSON": (["UPDATE preferences SET switched_off_kinds = 'none'"], DAMAGED),
    "bytes for a title": (["UPDATE topics SET title = x'00ff'"], DAMAGED),
    "a missing column": (["ALTER TABLE topics DROP COLUMN title"], DAMAGED),
    # Good JSON, but not the list or dict that the pages read.
    "a number for the kinds": (["UPDATE preferences SET switched_off_kinds = '5'"], DAMAGED),
    "a number among the kinds": (["UPDATE preferences SET switched_off_kinds = '[5]'"], DAMAGED),
    "null for the kinds": (["UPDATE preferences SET switched_off_kinds = 'null'"], DAMAGED),
    "a dict for the quiz": (["INSERT INTO daily_quizzes VALUES ('2026-12-03', '{}', 0)"], DAMAGED),
    "a text in the quiz": (["""INSERT INTO daily_quizzes VALUES ('2026-12-03', '["1"]', 0)"""], DAMAGED),
    "a text for the choices": (["""UPDATE cards SET choices = '"abc"'"""], DAMAGED),
    "a number among the choices": (["UPDATE cards SET choices = '[1]'"], DAMAGED),
    "a list for the content": (["UPDATE cards SET content = '[1]'"], DAMAGED),
    "a text for the categories": (["""UPDATE topics SET categories = '"history"'"""], DAMAGED),
    "a number among the categories": (["UPDATE topics SET categories = '[1]'"], DAMAGED),
    "null for the categories": (["UPDATE topics SET categories = 'null'"], DAMAGED),
}


def fill(database_file: Path, title: str) -> None:
    """A database of the app with a topic of this title, and something in other tables."""
    engine = make_engine(f"sqlite:///{database_file}")
    init_db(engine)
    with make_session_factory(engine)() as db:
        source = make_source(db, make_topic(db, title=title))
        card = make_card(db, source)
        make_card(db, source).suspended = True
        make_card(db, source).set_aside = True
        db.add(Review(card=card, rating=Rating.GOOD, reviewed_at=ANSWERED_AT))
        db.add(StudyDay(day=date(2026, 12, 3), cards_reviewed=1))
        db.add(Preferences(questions_per_day=7, switched_off_kinds=[], color_scheme="ocean"))
        db.commit()
    engine.dispose()


def run_sql(database_file: Path, *statements: str) -> None:
    with closing(sqlite3.connect(database_file)) as connection, connection:
        for statement in statements:
            connection.execute(statement)


def read_rows(database_file: Path) -> dict[str, list[tuple]]:
    with closing(sqlite3.connect(database_file)) as connection:
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        return {
            name: connection.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall() for (name,) in tables
        }


def check(backup_file: Path) -> backup.CheckedBackup:
    with backup_file.open("rb") as file:
        return check_backup(file)


def files_in(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


@pytest.fixture
def database_file(tmp_path) -> Path:
    """The app's database."""
    folder = tmp_path / "app"
    folder.mkdir()
    database_file = folder / "daily_recall.db"
    fill(database_file, "In the app")
    return database_file


@pytest.fixture
def backup_file(tmp_path) -> Path:
    backup_file = tmp_path / "my backup.db"
    fill(backup_file, "In the backup")
    return backup_file


@pytest.fixture
def temporary_folder(tmp_path, monkeypatch) -> Path:
    """Where the temporary folders go during the test."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(folder))
    return folder


def test_the_summary_counts_the_cards_that_are_in_the_quiz(database_file):
    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        summary = summarize(db)
    engine.dispose()

    assert summary == DataSummary(topics=1, cards=1, answers=1, last_answer_at=ANSWERED_AT)


def test_the_summary_of_an_empty_app(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'new.db'}")
    init_db(engine)
    with make_session_factory(engine)() as db:
        assert summarize(db) == DataSummary(topics=0, cards=0, answers=0, last_answer_at=None)
    engine.dispose()


def test_checking_keeps_a_prepared_copy_and_leaves_the_file_alone(backup_file, temporary_folder):
    original = backup_file.read_bytes()

    checked = check(backup_file)

    assert checked.summary == DataSummary(topics=1, cards=1, answers=1, last_answer_at=ANSWERED_AT)
    assert checked.database_file.parent.parent == temporary_folder
    assert not checked.is_restored
    assert len(checked.token) > 30
    assert check(backup_file).token != checked.token
    assert backup_file.read_bytes() == original


def test_every_table_gets_the_rows_of_the_backup(database_file, backup_file):
    expected = read_rows(backup_file)

    restore_backup(check(backup_file), database_file)

    assert read_rows(database_file) == expected


def test_what_was_there_is_copied_first_and_can_be_restored(database_file, backup_file):
    before = read_rows(database_file)

    restore_backup(check(backup_file), database_file)

    [copy] = saved_copies(database_file)
    assert copy.reason == CopyReason.RESTORE
    assert read_rows(copy.file) == before

    restore_backup(check(copy.file), database_file)

    assert read_rows(database_file) == before
    assert len(saved_copies(database_file)) == 2


def test_only_the_newest_three_copies_from_before_a_restore_stay(database_file, backup_file):
    for _ in range(5):
        restore_backup(check(backup_file), database_file)

    assert len(saved_copies(database_file)) == 3


def test_a_backup_of_the_first_version_is_brought_up_to_date(database_file, tmp_path):
    first_version_file = tmp_path / "first version.db"
    run_sql(first_version_file, *FIRST_VERSION_TABLES, *FIRST_VERSION_ROWS)
    original = first_version_file.read_bytes()

    checked = check(first_version_file)
    restore_backup(checked, database_file)

    assert (checked.summary.topics, checked.summary.cards, checked.summary.answers) == (1, 2, 3)
    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        assert db.scalars(select(Topic.title)).all() == ["Assyria"]
        preferences = db.scalars(select(Preferences)).one()
        assert (preferences.questions_per_day, preferences.color_scheme) == (5, "violet")
        assert db.scalars(select(Review.feedback)).all() == ["", "", ""]
    engine.dispose()
    assert first_version_file.read_bytes() == original
    assert files_in(first_version_file.parent).count("first version.db") == 1
    assert not list(first_version_file.parent.glob("*before-*"))


def read_named_rows(database_file: Path) -> dict[str, list[dict]]:
    """Like read_rows, by column name: an updated table has its new columns in another place."""
    with closing(sqlite3.connect(database_file)) as connection:
        connection.row_factory = sqlite3.Row
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        return {
            name: [dict(row) for row in connection.execute(f"SELECT * FROM {name} ORDER BY rowid")]
            for (name,) in tables
        }


NEW_SEARCH_VALUES = {"years_error": ""}
NEW_TOPIC_VALUES = {"categories": "[]"} | NEW_SEARCH_VALUES
NEW_TIMELINE_VALUES = {"timeline_status": "", "timeline_error": ""}
NEW_SOURCE_VALUES = {"ai_chosen": 0, "nothing_left": 0} | NEW_TIMELINE_VALUES
NEW_WEB_VALUES = {"web_url": "", "web_title": ""}


def test_a_backup_of_version_1_can_be_restored_with_every_row(database_file, backup_file):
    run_sql(backup_file, *BACK_TO_VERSION_1)
    old_rows = read_named_rows(backup_file)

    checked = check(backup_file)
    restore_backup(checked, database_file)

    assert checked.summary == DataSummary(topics=1, cards=1, answers=1, last_answer_at=ANSWERED_AT)
    new_card_values = {"ai_chosen": 0, "explanation": ""} | NEW_WEB_VALUES
    assert read_named_rows(database_file) == old_rows | {
        "topics": [topic | NEW_TOPIC_VALUES for topic in old_rows["topics"]],
        "note_sources": [source | NEW_SOURCE_VALUES for source in old_rows["note_sources"]],
        "cards": [card | new_card_values for card in old_rows["cards"]],
        "preferences": [preferences | {"ai_chosen_on": 1} for preferences in old_rows["preferences"]],
        "token_counts": [],
        "timeline_entries": [],
    }


def test_a_backup_from_before_the_web_search_can_be_restored_with_every_row(database_file, backup_file):
    run_sql(backup_file, *BEFORE_THE_WEB_SEARCH)
    old_rows = read_named_rows(backup_file)

    restore_backup(check(backup_file), database_file)

    assert read_named_rows(database_file) == old_rows | {
        "topics": [topic | NEW_TOPIC_VALUES for topic in old_rows["topics"]],
        "note_sources": [source | NEW_SOURCE_VALUES for source in old_rows["note_sources"]],
        "cards": [card | NEW_WEB_VALUES for card in old_rows["cards"]],
        "token_counts": [],
        "timeline_entries": [],
    }


def test_a_backup_of_version_3_gives_its_topics_no_categories(database_file, backup_file):
    run_sql(backup_file, *BACK_TO_VERSION_3)
    old_rows = read_named_rows(backup_file)

    restore_backup(check(backup_file), database_file)

    assert read_named_rows(database_file) == old_rows | {
        "topics": [topic | NEW_TOPIC_VALUES for topic in old_rows["topics"]],
        "note_sources": [source | NEW_TIMELINE_VALUES for source in old_rows["note_sources"]],
        "timeline_entries": [],
    }


def test_a_backup_of_version_4_leaves_all_notes_unread_for_the_timeline(database_file, backup_file):
    run_sql(backup_file, *BACK_TO_VERSION_4)
    old_rows = read_named_rows(backup_file)

    restore_backup(check(backup_file), database_file)

    assert read_named_rows(database_file) == old_rows | {
        "topics": [topic | NEW_SEARCH_VALUES for topic in old_rows["topics"]],
        "note_sources": [source | NEW_TIMELINE_VALUES for source in old_rows["note_sources"]],
        "timeline_entries": [],
    }


def test_a_backup_keeps_the_timeline(database_file, backup_file):
    engine = make_engine(f"sqlite:///{backup_file}")
    with make_session_factory(engine)() as db:
        source = db.scalars(select(NoteSource)).one()
        source.timeline_status = TimelineStatus.READ
        source.timeline_entries = [
            TimelineEntry(kind="event", name="The fall", when_text="612 BC", start_year=-612,
                          end_year=-612, quote="It fell in 612 BC."),
            TimelineEntry(kind="lived", name="Someone", quote="Someone was there."),
        ]  # fmt: skip
        db.commit()
    engine.dispose()

    restore_backup(check(backup_file), database_file)

    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        entries = db.scalars(select(TimelineEntry).order_by(TimelineEntry.id))
        assert [(one.name, one.start_year) for one in entries] == [("The fall", -612), ("Someone", None)]
        assert db.scalars(select(NoteSource.timeline_status)).all() == [TimelineStatus.READ]
    engine.dispose()


def test_a_backup_keeps_the_categories_of_a_topic(database_file, backup_file):
    run_sql(backup_file, """UPDATE topics SET categories = '["history", "philosophy"]'""")

    restore_backup(check(backup_file), database_file)

    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        assert db.scalars(select(Topic.categories)).all() == [["history", "philosophy"]]
    engine.dispose()


def test_a_restore_brings_the_token_counts_of_the_backup(database_file, backup_file):
    add_tokens(database_file, ModelRole.CARD_MAKER, 1000, 100)
    add_tokens(backup_file, ModelRole.ANSWER_CHECKER, 20, 2)

    restore_backup(check(backup_file), database_file)

    today = date.today().isoformat()
    assert read_rows(database_file)["token_counts"] == [("answer_checker", 20, 2, today)]


def test_a_backup_of_version_2_leaves_no_token_counts(database_file, backup_file):
    add_tokens(database_file, ModelRole.CARD_MAKER, 1000, 100)
    run_sql(backup_file, "DROP TABLE token_counts", "PRAGMA user_version = 2")
    old_rows = read_rows(backup_file)

    restore_backup(check(backup_file), database_file)

    assert read_rows(database_file) == old_rows | {"token_counts": []}


def test_a_backup_keeps_all_that_belongs_to_an_ai_chosen_card(database_file, backup_file):
    engine = make_engine(f"sqlite:///{backup_file}")
    with make_session_factory(engine)() as db:
        topic = db.scalars(select(Topic)).one()
        source = make_source(db, topic, text="", ai_chosen=True)
        source.nothing_left = True
        make_ai_chosen_card(db, source)
        db.commit()
    engine.dispose()

    restore_backup(check(backup_file), database_file)

    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        [card] = db.scalars(select(Card).where(Card.ai_chosen.is_(True)))
        assert (card.explanation, card.source_quote) == ("Tomatoes come from the Americas.", "")
        assert (card.web_url, card.web_title) == (
            "https://www.example.com/tomatoes",
            "History of the tomato",
        )
        assert (card.source.ai_chosen, card.source.nothing_left) == (True, True)
    engine.dispose()


def test_notes_that_were_being_made_are_failed_with_regenerate(database_file, backup_file):
    run_sql(backup_file, f"UPDATE note_sources SET status = '{SourceStatus.GENERATING}'")

    restore_backup(check(backup_file), database_file)

    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        source = db.scalars(select(NoteSource)).one()
        assert (source.status, source.error) == (SourceStatus.FAILED, INTERRUPTED_MESSAGE)
    engine.dispose()
    assert INTERRUPTED_MESSAGE == "Making cards was interrupted. Press Regenerate cards."


def test_an_extra_table_is_ignored(database_file, backup_file):
    run_sql(backup_file, "CREATE TABLE extra (words TEXT)", "INSERT INTO extra VALUES ('more')")

    restore_backup(check(backup_file), database_file)

    rows = read_rows(database_file)
    assert "extra" not in rows
    assert rows["topics"][0][1] == "In the backup"


def test_dangling_references_are_not_refused(database_file, backup_file):
    """The app can have made them itself."""
    run_sql(backup_file, "DELETE FROM topics")

    restore_backup(check(backup_file), database_file)

    assert read_rows(database_file)["topics"] == []


def test_a_session_that_was_open_reads_the_new_rows(database_file, backup_file):
    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        assert db.scalars(select(Topic.title)).all() == ["In the app"]

        restore_backup(check(backup_file), database_file)

        assert db.scalars(select(Topic.title)).all() == ["In the backup"]
    engine.dispose()


@pytest.mark.parametrize("nothing", ["NULL", "'null'"], ids=["no value", "JSON null"])
def test_a_card_without_choices_and_content_is_not_refused(backup_file, nothing):
    run_sql(backup_file, f"UPDATE cards SET choices = {nothing}, content = {nothing}")

    assert check(backup_file).summary.cards == 1


def test_every_json_column_has_a_shape():
    json_columns = {
        column
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if isinstance(column.type, JSON)
    }

    assert set(backup.JSON_SHAPES) == json_columns


# --- Files that are refused ------------------------------------------------------------------------------


def assert_refused(data: bytes, message: str, temporary_folder: Path) -> None:
    with pytest.raises(BackupError) as error:
        check_backup(io.BytesIO(data))

    assert str(error.value) == message
    assert files_in(temporary_folder) == []


@pytest.mark.parametrize("statements, message", WRONG_CHANGES.values(), ids=WRONG_CHANGES.keys())
def test_a_changed_backup_is_refused(backup_file, temporary_folder, statements, message):
    run_sql(backup_file, *statements)

    assert_refused(backup_file.read_bytes(), message, temporary_folder)


def test_a_backup_with_books_instead_of_topics_is_refused_and_nothing_is_changed(
    database_file, backup_file, temporary_folder
):
    run_sql(
        backup_file,
        "ALTER TABLE topics RENAME TO books",
        "ALTER TABLE note_sources RENAME COLUMN topic_id TO book_id",
        "ALTER TABLE cards RENAME COLUMN topic_id TO book_id",
    )
    rows_of_the_app = read_rows(database_file)
    data = backup_file.read_bytes()

    assert_refused(data, NOT_A_BACKUP, temporary_folder)

    assert read_rows(database_file) == rows_of_the_app
    assert backup_file.read_bytes() == data


@pytest.mark.parametrize(
    "data", [b"", b"SQLite", b"# Notes on Nineveh\n\nIt fell."], ids=["empty", "too short", "a text file"]
)
def test_another_kind_of_file_is_refused(data, temporary_folder):
    assert_refused(data, NOT_A_BACKUP, temporary_folder)


def test_the_database_of_another_app_is_refused(tmp_path, temporary_folder):
    other_file = tmp_path / "other.db"
    run_sql(other_file, "CREATE TABLE contacts (name TEXT)", "CREATE TABLE cards (name TEXT)")

    assert_refused(other_file.read_bytes(), NOT_A_BACKUP, temporary_folder)


def test_a_cut_off_backup_is_refused(backup_file, temporary_folder):
    data = backup_file.read_bytes()

    assert_refused(data[: len(data) // 2], DAMAGED, temporary_folder)


def test_a_backup_with_a_part_overwritten_is_refused(backup_file, temporary_folder):
    data = bytearray(backup_file.read_bytes())
    data[4096:12288] = b"\xff" * 8192

    assert_refused(bytes(data), DAMAGED, temporary_folder)


def test_damage_that_reading_the_rows_would_not_notice_is_refused(backup_file, temporary_folder):
    """An index that does not fit its table: nothing here reads it, so only SQLite's own check finds it."""
    with closing(sqlite3.connect(backup_file)) as connection:
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        query = "SELECT rootpage FROM sqlite_master WHERE name = 'ix_cards_due'"
        first_byte = (connection.execute(query).fetchone()[0] - 1) * page_size
    data = bytearray(backup_file.read_bytes())
    # The year of one date in the index.
    year = data.index(str(date.today().year).encode(), first_byte, first_byte + page_size)
    data[year : year + 4] = b"1999"

    assert_refused(bytes(data), DAMAGED, temporary_folder)


def test_a_file_that_is_too_big_is_refused(backup_file, temporary_folder, monkeypatch):
    monkeypatch.setattr(backup, "MAX_BACKUP_BYTES", backup_file.stat().st_size - 1)

    assert_refused(
        backup_file.read_bytes(), "This file is too big to be a backup of Daily Recall.", temporary_folder
    )

    monkeypatch.setattr(backup, "MAX_BACKUP_BYTES", backup_file.stat().st_size)
    assert check(backup_file).summary.topics == 1


def test_the_biggest_backup_is_200_mb():
    assert backup.MAX_BACKUP_BYTES == 200 * 1024 * 1024


def sqlite_disk_full() -> sqlite3.OperationalError:
    error = sqlite3.OperationalError("database or disk is full")
    error.sqlite_errorname = "SQLITE_FULL"
    return error


@pytest.mark.parametrize(
    "disk_error",
    [OSError(errno.ENOSPC, "No space left on device"), sqlite_disk_full()],
    ids=["for a file", "for SQLite"],
)
def test_a_full_disk_during_the_check_is_not_taken_for_damage(
    backup_file, temporary_folder, monkeypatch, disk_error
):
    # A backup from before the numbers is copied before it is updated.
    run_sql(backup_file, "PRAGMA user_version = 0")

    def fill_the_disk(_database_file: Path, _copy_file: Path) -> None:
        raise disk_error

    monkeypatch.setattr(copies, "copy_database", fill_the_disk)

    message = f"The backup could not be restored: {disk_error}. Nothing was changed."
    assert_refused(backup_file.read_bytes(), message, temporary_folder)


# --- Failures while replacing ----------------------------------------------------------------------------


def assert_restore_fails(
    database_file: Path, checked: backup.CheckedBackup, message: str, rows_before: dict
) -> None:
    with pytest.raises(BackupError) as error:
        restore_backup(checked, database_file)

    assert str(error.value) == message
    assert read_rows(database_file) == rows_before
    assert files_in(database_file.parent) == [database_file.name]
    with closing(sqlite3.connect(database_file)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


@pytest.mark.parametrize("table", ["daily_quizzes", "study_days", "cards", "reviews"])
def test_a_failure_while_replacing_keeps_all_old_rows(database_file, backup_file, table):
    run_sql(backup_file, "INSERT INTO daily_quizzes VALUES ('2026-12-03', '[1]', 0)")
    checked = check(backup_file)
    # A real failure in the middle: the tables before this one are replaced by then.
    run_sql(
        database_file,
        f"CREATE TRIGGER fail BEFORE INSERT ON {table} BEGIN SELECT RAISE(ABORT, 'no more room'); END",
    )
    before = read_rows(database_file)

    message = "The backup could not be restored: no more room. Nothing was changed."
    assert_restore_fails(database_file, checked, message, before)

    run_sql(database_file, "DROP TRIGGER fail")
    restore_backup(checked, database_file)
    assert read_rows(database_file) == read_rows(checked.database_file)


def test_when_the_copy_fails_nothing_is_replaced(database_file, backup_file, monkeypatch):
    checked = check(backup_file)
    before = read_rows(database_file)

    def copy_half(_database_file: Path, copy_file: Path) -> None:
        copy_file.write_bytes(b"half a copy")
        raise sqlite_disk_full()

    monkeypatch.setattr(copies, "copy_database", copy_half)

    message = "The backup could not be restored: database or disk is full. Nothing was changed."
    assert_restore_fails(database_file, checked, message, before)


def test_while_something_else_is_writing_nothing_is_replaced(database_file, backup_file, monkeypatch):
    checked = check(backup_file)
    before = read_rows(database_file)
    monkeypatch.setattr(backup, "BUSY_TIMEOUT_SECONDS", 0.1)

    with closing(sqlite3.connect(database_file, isolation_level=None)) as other_connection:
        other_connection.execute("BEGIN IMMEDIATE")

        with pytest.raises(BackupError, match="locked. Nothing was changed"):
            restore_backup(checked, database_file)

    assert read_rows(database_file) == before
    assert files_in(database_file.parent) == [database_file.name]


def test_a_failed_restore_deletes_no_earlier_copy(database_file, backup_file, monkeypatch):
    checked = check(backup_file)
    earlier = [
        database_file.with_name(f"daily_recall.before-restore-2026-01-0{day}-120000.db")
        for day in range(1, 5)
    ]
    for copy_file in earlier:
        shutil.copy(database_file, copy_file)
    run_sql(database_file, "CREATE TRIGGER fail BEFORE INSERT ON cards BEGIN SELECT RAISE(ABORT, 'no'); END")

    with pytest.raises(BackupError):
        restore_backup(checked, database_file)

    assert all(copy_file.exists() for copy_file in earlier)


def test_the_answers_of_yesterday_are_the_last_ones(database_file):
    yesterday = datetime.now() - timedelta(days=1)
    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        db.add(Review(card_id=1, rating=Rating.GOOD, reviewed_at=yesterday))
        db.commit()

        assert summarize(db).last_answer_at == yesterday
    engine.dispose()
