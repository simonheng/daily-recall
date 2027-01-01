"""Updating a database made by the first version of the app, and calling init_db() on every start."""

import hashlib
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.pool import StaticPool

from quiz import copies, migrations
from quiz.db import init_db, make_engine, make_session_factory
from quiz.library import delete_topic
from quiz.migrations import DATABASE_VERSION, ConversionError
from quiz.models import Base, Card, NoteSource, Preferences, Review, StudyDay, Topic
from quiz.preferences import load_preferences
from quiz.question_types.kinds import Kind
from tests.factories import make_card, make_source, make_topic
from tests.old_databases import (
    BACK_TO_VERSION_1,
    BACK_TO_VERSION_3,
    BACK_TO_VERSION_4,
    BEFORE_THE_WEB_SEARCH,
    BEFORE_TOPICS_TABLES,
    FIRST_VERSION_ROWS,
    FIRST_VERSION_TABLES,
)


@pytest.fixture
def empty_engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'quiz.db'}")
    yield engine
    engine.dispose()


@pytest.fixture
def first_version_engine(empty_engine):
    with empty_engine.begin() as connection:
        for statement in FIRST_VERSION_TABLES + FIRST_VERSION_ROWS:
            connection.execute(text(statement))
    return empty_engine


def all_rows(engine) -> dict[str, list]:
    with engine.connect() as connection:
        return {
            table_name: connection.execute(text(f"SELECT * FROM {table_name}")).all()
            for table_name in inspect(connection).get_table_names()
        }


def table_definitions(engine) -> dict[str, list[tuple]]:
    """Name, type and nullability of every column, per table."""
    inspector = inspect(engine)
    return {
        table_name: [
            (column["name"], str(column["type"]), column["nullable"])
            for column in inspector.get_columns(table_name)
        ]
        for table_name in inspector.get_table_names()
    }


def test_flashcards_become_free_text_and_keep_everything_else(first_version_engine):
    init_db(first_version_engine)

    with make_session_factory(first_version_engine)() as db:
        former_flashcard, multiple_choice = db.query(Card).order_by(Card.id).all()
        assert former_flashcard.kind == Kind.FREE_TEXT
        assert former_flashcard.question == "Who was Ashur?"
        assert former_flashcard.answer == "A god and a city."
        assert former_flashcard.fsrs_state == '{"card_id": 1}'
        assert former_flashcard.review_count == 2
        assert (former_flashcard.content, former_flashcard.other_source_id) == (None, None)

        assert multiple_choice.kind == Kind.MULTIPLE_CHOICE
        assert multiple_choice.choices == ["Nineveh", "Ur", "Uruk", "Babylon"]


def test_review_history_and_study_days_are_kept(first_version_engine):
    before = all_rows(first_version_engine)

    init_db(first_version_engine)

    after = all_rows(first_version_engine)
    # Reviews from before the feedback was saved get an empty one.
    assert after["reviews"] == [(*review, "") for review in before["reviews"]]
    assert after["study_days"] == before["study_days"]
    with make_session_factory(first_version_engine)() as db:
        assert [review.rating for review in db.get(Card, 1).reviews] == [1, 3]
        assert db.get(StudyDay, date(2026, 12, 5)).cards_reviewed == 2


def test_running_again_changes_nothing(first_version_engine):
    init_db(first_version_engine)
    after_first_run = all_rows(first_version_engine)

    init_db(first_version_engine)

    assert all_rows(first_version_engine) == after_first_run


def test_an_update_that_stopped_halfway_is_finished(first_version_engine):
    with first_version_engine.begin() as connection:
        connection.execute(text("ALTER TABLE cards ADD COLUMN content JSON"))

    init_db(first_version_engine)

    with make_session_factory(first_version_engine)() as db:
        assert db.get(Card, 1).other_source_id is None
        assert db.get(Card, 1).kind == Kind.FREE_TEXT


def test_a_database_from_before_the_shared_quiz_gets_its_table_and_keeps_everything(first_version_engine):
    init_db(first_version_engine)
    with first_version_engine.begin() as connection:
        connection.execute(text("DROP TABLE daily_quizzes"))
    before = all_rows(first_version_engine)

    init_db(first_version_engine)

    after = all_rows(first_version_engine)
    assert after.pop("daily_quizzes") == []
    assert after == before


def test_settings_from_before_the_colour_schemes_are_kept_and_get_violet(empty_engine):
    preferences_table = next(sql for sql in BEFORE_TOPICS_TABLES if "CREATE TABLE preferences" in sql)
    with empty_engine.begin() as connection:
        connection.execute(text(preferences_table))
        connection.execute(text("""INSERT INTO preferences VALUES (1, 7, '["defend_view"]')"""))

    init_db(empty_engine)
    init_db(empty_engine)

    with make_session_factory(empty_engine)() as db:
        preferences = load_preferences(db)
        assert (preferences.questions_per_day, preferences.switched_off_kinds) == (7, [Kind.DEFEND_VIEW])
        assert preferences.color_scheme == "violet"
        assert preferences.ai_chosen_on is True


def test_reviews_from_before_the_feedback_are_kept_however_often_the_app_starts(empty_engine):
    reviews = [
        (number, 1, 1 + number % 4, f"Answer {number}", f"2026-12-{number:02} 08:00:00.000000")
        for number in range(1, 25)
    ]
    reviews_table = next(sql for sql in BEFORE_TOPICS_TABLES if "CREATE TABLE reviews" in sql)
    with empty_engine.begin() as connection:
        connection.execute(text(reviews_table))
        for review in reviews:
            connection.execute(text(f"INSERT INTO reviews VALUES {review}"))

    init_db(empty_engine)
    init_db(empty_engine)

    assert all_rows(empty_engine)["reviews"] == [(*review, "") for review in reviews]


def test_an_older_version_of_the_app_can_still_save_answers(first_version_engine):
    init_db(first_version_engine)

    with first_version_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO reviews (card_id, rating, answer_text, reviewed_at) "
                "VALUES (1, 3, 'Ashur', '2026-12-06 08:00:00.000000')"
            )
        )

    with make_session_factory(first_version_engine)() as db:
        assert db.get(Card, 1).reviews[-1].feedback == ""


def test_updated_database_can_store_and_delete_a_comparison(first_version_engine):
    init_db(first_version_engine)

    with make_session_factory(first_version_engine)() as db:
        second_topic = Topic(title="Persians")
        second_source = NoteSource(topic=second_topic, name="Pasted notes", text="Notes")
        db.add(second_source)
        db.flush()
        card = db.get(Card, 1)
        card.other_source_id = second_source.id
        card.content = {"other_quote": "Notes"}
        db.commit()

        delete_topic(db, second_topic)
        db.commit()

        assert [card.id for card in db.query(Card)] == [2]
        assert [review.card_id for review in db.query(Review)] == [2]


def test_new_database_starts_empty_and_can_be_started_again(empty_engine):
    init_db(empty_engine)
    init_db(empty_engine)

    assert set(all_rows(empty_engine)) == {
        "topics",
        "note_sources",
        "cards",
        "reviews",
        "study_days",
        "preferences",
        "daily_quizzes",
        "token_counts",
        "timeline_entries",
    }
    assert not any(all_rows(empty_engine).values())


def test_updated_and_new_databases_have_the_same_columns(first_version_engine, tmp_path):
    new_engine = make_engine(f"sqlite:///{tmp_path / 'new.db'}")
    init_db(new_engine)
    init_db(first_version_engine)

    updated_tables = table_definitions(first_version_engine)
    new_tables = table_definitions(new_engine)
    new_engine.dispose()
    # The updated table has the added columns at the end, so compare without order.
    assert {name: set(columns) for name, columns in updated_tables.items()} == {
        name: set(columns) for name, columns in new_tables.items()
    }


def test_existing_cards_are_not_set_aside_and_removed_ones_stay_removed(first_version_engine):
    with first_version_engine.begin() as connection:
        connection.execute(text("UPDATE cards SET suspended = 1 WHERE id = 2"))

    init_db(first_version_engine)

    with make_session_factory(first_version_engine)() as db:
        cards = db.query(Card).order_by(Card.id).all()
        assert [(card.set_aside, card.suspended) for card in cards] == [(False, False), (False, True)]


def test_cards_set_aside_before_there_were_reasons_count_as_small_details(first_version_engine):
    """An empty other answer is what says "a small detail"."""
    with first_version_engine.begin() as connection:
        for statement in [
            "ALTER TABLE cards ADD COLUMN content JSON",
            "ALTER TABLE cards ADD COLUMN other_source_id INTEGER REFERENCES note_sources (id)",
            "ALTER TABLE cards ADD COLUMN set_aside BOOLEAN NOT NULL DEFAULT 0",
            "UPDATE cards SET set_aside = 1 WHERE id = 2",
        ]:
            connection.execute(text(statement))

    init_db(first_version_engine)
    after_first_start = all_rows(first_version_engine)
    init_db(first_version_engine)

    assert all_rows(first_version_engine) == after_first_start
    with make_session_factory(first_version_engine)() as db:
        cards = db.query(Card).order_by(Card.id).all()
        assert [(card.set_aside, card.other_answer) for card in cards] == [(False, ""), (True, "")]


def test_an_older_version_of_the_app_can_still_add_cards(empty_engine):
    init_db(empty_engine)

    with empty_engine.begin() as connection:
        # Without the columns it does not know.
        connection.execute(
            text(
                "INSERT INTO cards (topic_id, source_id, kind, question, answer, source_quote, "
                "fsrs_state, due, review_count, suspended, created_at) "
                "VALUES (1, 1, 'free_text', 'Q', 'A', 'quote', '{}', "
                "'2026-12-06 08:00:00.000000', 0, 0, '2026-12-06 08:00:00.000000')"
            )
        )

    with make_session_factory(empty_engine)() as db:
        card = db.get(Card, 1)
        assert (card.set_aside, card.other_answer) == (False, "")
        assert (card.ai_chosen, card.explanation) == (False, "")
        assert (card.web_url, card.web_title) == ("", "")


def test_an_older_version_of_the_app_can_still_add_notes(empty_engine):
    init_db(empty_engine)

    with empty_engine.begin() as connection:
        # Without the columns it does not know.
        connection.execute(
            text(
                "INSERT INTO note_sources (topic_id, name, text, status, sections_total, sections_done, "
                "error, created_at) VALUES (1, 'Pasted notes', 'Notes', 'done', 1, 1, '', "
                "'2026-12-06 08:00:00.000000')"
            )
        )

    with make_session_factory(empty_engine)() as db:
        source = db.get(NoteSource, 1)
        assert (source.ai_chosen, source.nothing_left) == (False, False)
        assert (source.timeline_status, source.timeline_error) == ("", "")


def test_an_older_version_of_the_app_can_still_add_topics(empty_engine):
    init_db(empty_engine)

    with empty_engine.begin() as connection:
        # Without the columns it does not know.
        connection.execute(
            text(
                "INSERT INTO topics (title, author, created_at) "
                "VALUES ('Persians', '', '2026-12-06 08:00:00.000000')"
            )
        )

    with make_session_factory(empty_engine)() as db:
        assert db.get(Topic, 1).categories == []


# --- The version number and the copy before an update ----------------------------------------------------

# Change both together: the number of quiz/migrations.py and a fingerprint of the tables it stands for.
VERSION_AND_TABLES = (6, "c1eb2eac425f")


def run_sql(database_file: Path, *statements: str) -> None:
    with closing(sqlite3.connect(database_file)) as connection, connection:
        for statement in statements:
            connection.execute(statement)


def contents(database_file: Path) -> tuple[int, dict, dict]:
    """The version number, the SQL of every table and index, and every row."""
    with closing(sqlite3.connect(database_file)) as connection:
        number = connection.execute("PRAGMA user_version").fetchone()[0]
        definitions = dict(connection.execute("SELECT name, sql FROM sqlite_master"))
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        rows = {name: connection.execute(f"SELECT * FROM {name}").fetchall() for (name,) in tables}
    return number, definitions, rows


def start(database_file: Path) -> None:
    engine = make_engine(f"sqlite:///{database_file}")
    try:
        init_db(engine)
    finally:
        engine.dispose()


def update_copies(database_file: Path) -> list[Path]:
    """Every file with "before-update" in its name, also unfinished ones."""
    return sorted(database_file.parent.glob("*before-update*"))


@pytest.fixture
def old_database(tmp_path) -> Path:
    """From before the version numbers: without the newer columns and tables."""
    database_file = tmp_path / "daily_recall.db"
    run_sql(database_file, *FIRST_VERSION_TABLES, *FIRST_VERSION_ROWS)
    migrations.convert_books_to_topics(database_file)
    return database_file


def test_a_database_from_before_the_numbers_is_copied_and_gets_the_number(old_database):
    before = contents(old_database)

    start(old_database)

    number, definitions, rows = contents(old_database)
    assert number == DATABASE_VERSION == 6
    assert "daily_quizzes" in definitions
    assert {name: len(table_rows) for name, table_rows in rows.items() if table_rows} == {
        name: len(table_rows) for name, table_rows in before[2].items()
    }
    [copy_file] = update_copies(old_database)
    assert [copy.file for copy in copies.saved_copies(old_database)] == [copy_file]
    assert contents(copy_file) == before


def make_database_with_cards(database_file: Path) -> None:
    """A database of now with notes, two cards and saved settings."""
    start(database_file)
    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        source = make_source(db, make_topic(db))
        make_card(db, source)
        make_card(db, source).suspended = True
        db.add(Preferences(questions_per_day=7, switched_off_kinds=[], color_scheme="ocean"))
        db.commit()
    engine.dispose()


def test_a_version_1_database_is_copied_and_keeps_every_row(tmp_path):
    database_file = tmp_path / "daily_recall.db"
    make_database_with_cards(database_file)
    run_sql(database_file, *BACK_TO_VERSION_1)
    before = contents(database_file)

    start(database_file)

    number, _, rows = contents(database_file)
    old_rows = before[2]
    assert number == DATABASE_VERSION
    # The new columns are at the end: not AI-chosen, no explanation, address or title, the switch on, and no
    # categories.
    assert rows == old_rows | {
        "topics": [(*topic, "[]", "") for topic in old_rows["topics"]],
        "note_sources": [(*source, 0, 0, "", "") for source in old_rows["note_sources"]],
        "cards": [(*card, 0, "", "", "") for card in old_rows["cards"]],
        "preferences": [(*preferences, 1) for preferences in old_rows["preferences"]],
        "token_counts": [],
        "timeline_entries": [],
    }
    assert len(rows["cards"]) == 2
    [copy_file] = update_copies(database_file)
    assert contents(copy_file) == before


def test_a_version_2_database_from_before_the_web_search_gets_the_columns(tmp_path):
    database_file = tmp_path / "daily_recall.db"
    make_database_with_cards(database_file)
    run_sql(database_file, *BEFORE_THE_WEB_SEARCH)
    old_rows = contents(database_file)[2]

    start(database_file)

    number, _, rows = contents(database_file)
    assert number == DATABASE_VERSION
    assert rows == old_rows | {
        "topics": [(*topic, "[]", "") for topic in old_rows["topics"]],
        "note_sources": [(*source, 0, 0, "", "") for source in old_rows["note_sources"]],
        "cards": [(*card, "", "") for card in old_rows["cards"]],
        "token_counts": [],
        "timeline_entries": [],
    }
    # The number did not change, so there is no copy.
    assert update_copies(database_file) == []


def test_a_version_2_database_is_copied_and_gets_the_token_counts(tmp_path):
    database_file = tmp_path / "daily_recall.db"
    make_database_with_cards(database_file)
    run_sql(database_file, "DROP TABLE token_counts", "PRAGMA user_version = 2")
    before = contents(database_file)

    start(database_file)

    number, _, rows = contents(database_file)
    assert number == DATABASE_VERSION
    assert rows == before[2] | {"token_counts": []}
    [copy_file] = update_copies(database_file)
    assert contents(copy_file) == before


def test_a_version_3_database_is_copied_and_its_topics_get_no_categories(tmp_path):
    database_file = tmp_path / "daily_recall.db"
    make_database_with_cards(database_file)
    run_sql(database_file, *BACK_TO_VERSION_3)
    before = contents(database_file)

    start(database_file)

    number, _, rows = contents(database_file)
    assert number == DATABASE_VERSION
    assert rows == before[2] | {
        "topics": [(*topic, "[]", "") for topic in before[2]["topics"]],
        "note_sources": [(*source, "", "") for source in before[2]["note_sources"]],
        "timeline_entries": [],
    }
    [copy_file] = update_copies(database_file)
    assert contents(copy_file) == before


def test_a_version_4_database_is_copied_and_its_notes_are_unread(tmp_path):
    database_file = tmp_path / "daily_recall.db"
    make_database_with_cards(database_file)
    run_sql(database_file, *BACK_TO_VERSION_4)
    before = contents(database_file)

    start(database_file)

    number, _, rows = contents(database_file)
    assert number == DATABASE_VERSION
    assert rows == before[2] | {
        "topics": [(*topic, "") for topic in before[2]["topics"]],
        "note_sources": [(*source, "", "") for source in before[2]["note_sources"]],
        "timeline_entries": [],
    }
    [copy_file] = update_copies(database_file)
    assert contents(copy_file) == before


def test_a_database_that_only_lacks_the_number_is_copied_once(tmp_path):
    database_file = tmp_path / "daily_recall.db"
    start(database_file)
    run_sql(database_file, "PRAGMA user_version = 0")
    before = contents(database_file)

    start(database_file)
    start(database_file)

    assert contents(database_file) == (DATABASE_VERSION, *before[1:])
    [copy_file] = update_copies(database_file)
    assert contents(copy_file) == before


def test_a_second_start_makes_no_copy(old_database):
    start(old_database)
    after_first_start = contents(old_database)
    copies_after_first_start = update_copies(old_database)

    start(old_database)

    assert contents(old_database) == after_first_start
    assert update_copies(old_database) == copies_after_first_start


def test_a_new_database_gets_the_number_and_no_copy(tmp_path):
    database_file = tmp_path / "daily_recall.db"

    start(database_file)
    start(database_file)

    assert contents(database_file)[0] == DATABASE_VERSION
    assert update_copies(database_file) == []


def test_a_database_in_memory_is_updated_without_a_copy(monkeypatch):
    def refuse(_database_file: Path, _copy_file: Path) -> None:
        raise AssertionError("Nothing to copy")

    monkeypatch.setattr(copies, "copy_database", refuse)
    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as connection:
        for statement in FIRST_VERSION_TABLES:
            connection.execute(text(statement))

    init_db(engine)

    with engine.connect() as connection:
        assert migrations.database_version(connection) == DATABASE_VERSION
    engine.dispose()


def test_a_database_of_a_newer_version_starts_and_keeps_its_number(old_database):
    run_sql(old_database, f"PRAGMA user_version = {DATABASE_VERSION + 1}")

    start(old_database)

    assert contents(old_database)[0] == DATABASE_VERSION + 1
    assert update_copies(old_database) == []


def test_a_database_with_books_keeps_both_copies(tmp_path):
    database_file = tmp_path / "book_recall.db"
    run_sql(database_file, *FIRST_VERSION_TABLES, *FIRST_VERSION_ROWS)

    start(database_file)

    [before_topics] = database_file.parent.glob("*before-topics*")
    assert before_topics.name == "book_recall.before-topics.db"
    [before_update] = update_copies(database_file)
    assert before_update.name.startswith("book_recall.before-update-")


def test_an_update_that_fails_halfway_changes_nothing(old_database, monkeypatch):
    before = contents(old_database)

    def fail(_connection) -> None:
        raise sqlite3.OperationalError("database or disk is full")

    # The last step, so the tables and columns are there by then.
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "turn_flashcards_into_free_text", fail)
        with pytest.raises(ConversionError, match="disk is full.*This update was undone"):
            start(old_database)

    assert contents(old_database) == before
    assert update_copies(old_database) == []

    start(old_database)

    assert contents(old_database)[0] == DATABASE_VERSION
    assert len(update_copies(old_database)) == 1


def test_a_failed_update_of_a_renamed_database_does_not_claim_that_nothing_changed(tmp_path, monkeypatch):
    database_file = tmp_path / "book_recall.db"
    run_sql(database_file, *FIRST_VERSION_TABLES, *FIRST_VERSION_ROWS)

    def fail(_connection) -> None:
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(migrations, "turn_flashcards_into_free_text", fail)

    with pytest.raises(ConversionError) as error:
        start(database_file)

    # The renaming from "book" is done, and stays.
    assert "topics" in contents(database_file)[1]
    assert "Nothing was changed" not in str(error.value)
    assert "This update was undone." in str(error.value)


def test_when_the_copy_before_an_update_fails_nothing_is_changed(old_database, monkeypatch):
    before = contents(old_database)

    def copy_half(_database_file: Path, copy_file: Path) -> None:
        copy_file.write_bytes(b"half a copy")
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(copies, "copy_database", copy_half)

    with pytest.raises(ConversionError, match="disk is full.*This update was undone"):
        start(old_database)

    assert contents(old_database) == before
    assert update_copies(old_database) == []


def test_a_start_killed_during_the_copy_is_cleared_up_by_the_next(old_database, monkeypatch):
    before = contents(old_database)

    def copy_half_and_be_killed(_database_file: Path, copy_file: Path) -> None:
        copy_file.write_bytes(b"half a copy")
        copy_file.with_name(f"{copy_file.name}-journal").write_bytes(b"half a journal")
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(copies, "copy_database", copy_half_and_be_killed)
        with pytest.raises(KeyboardInterrupt):
            start(old_database)

    assert [path.name for path in update_copies(old_database)] == [
        "daily_recall.before-update-unfinished.db",
        "daily_recall.before-update-unfinished.db-journal",
    ]

    start(old_database)

    [copy_file] = update_copies(old_database)
    assert contents(copy_file) == before


def test_two_starts_at_once_make_one_copy(old_database, monkeypatch):
    copy_database = copies.copy_database
    copying, go_on = threading.Event(), threading.Event()

    def copy_slowly(database_file: Path, copy_file: Path) -> None:
        copying.set()
        go_on.wait(timeout=3)
        copy_database(database_file, copy_file)

    monkeypatch.setattr(copies, "copy_database", copy_slowly)

    with ThreadPoolExecutor() as starts:
        first = starts.submit(start, old_database)
        assert copying.wait(timeout=3)
        second = starts.submit(start, old_database)
        # Time for the second start to reach the lock.
        time.sleep(0.5)
        go_on.set()
        first.result()
        second.result()

    assert len(update_copies(old_database)) == 1


def test_old_copies_go_after_an_update_that_succeeded(old_database, monkeypatch):
    earlier = [
        old_database.with_name(f"daily_recall.before-update-2026-01-0{day}-120000.db") for day in range(1, 4)
    ]
    for copy_file in earlier:
        copy_file.write_bytes(b"an earlier copy")

    def fail(_connection) -> None:
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as patch:
        patch.setattr(migrations, "turn_flashcards_into_free_text", fail)
        with pytest.raises(ConversionError):
            start(old_database)

    assert update_copies(old_database) == earlier

    start(old_database)

    assert len(update_copies(old_database)) == 3
    assert not earlier[0].exists()


def test_the_copies_are_next_to_the_database_wherever_it_is(tmp_path):
    database_file = tmp_path / "somewhere else" / "my notes.sqlite"
    database_file.parent.mkdir()
    run_sql(database_file, *FIRST_VERSION_TABLES)

    start(database_file)

    [copy_file] = update_copies(database_file)
    assert copy_file.name.startswith("my notes.before-update-")
    assert copy_file.suffix == ".sqlite"


def test_a_changed_table_needs_a_new_version_number():
    columns = sorted(
        (table.name, column.name, str(column.type), column.nullable)
        for table in Base.metadata.sorted_tables
        for column in table.columns
    )
    fingerprint = hashlib.sha256(repr(columns).encode()).hexdigest()[:12]

    assert (DATABASE_VERSION, fingerprint) == VERSION_AND_TABLES, (
        "The tables changed. Raise DATABASE_VERSION and update this fingerprint."
    )
