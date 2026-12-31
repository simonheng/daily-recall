"""Converting a database in which topics were still called books (quiz/migrations.py)."""

import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect

from quiz import copies, migrations
from quiz.config import Settings
from quiz.db import init_db, make_engine, make_session_factory
from quiz.library import delete_topic
from quiz.llm.fake import FakeProvider
from quiz.models import Card, Review, Topic
from quiz.web.helpers import current_quiz_day
from tests.old_databases import (
    BEFORE_TOPICS_TABLES,
    FIRST_VERSION_ROWS,
    FIRST_VERSION_TABLES,
    before_topics_rows,
)

Rows = dict[str, list[dict]]

# Added to the first version's rows, so it too has two books and a removed card.
SECOND_BOOK_ROWS = [
    "INSERT INTO books VALUES (2, 'Persians', '', '2026-12-03 10:00:00.000000')",
    """
    INSERT INTO note_sources
    VALUES (2, 2, 'Pasted notes', 'Cyrus.', 'done', 1, 1, '', '2026-12-03 10:00:00.000000')
    """,
    """
    INSERT INTO cards
    VALUES (3, 2, 2, 'flashcard', 'Who was Cyrus?', 'A king.', 'null', 'Cyrus', '{"card_id": 3}',
            '2026-12-22 08:30:00.000000', 0, 1, '2026-12-03 10:00:00.000000')
    """,
]

PREFERENCES_TABLE = next(sql for sql in BEFORE_TOPICS_TABLES if "CREATE TABLE preferences" in sql)
PREFERENCES_ROW = """INSERT INTO preferences VALUES (1, 7, '["compare_books", "defend_view"]')"""

# What a version between the first and the last one had added.
LATER_ADDITIONS = {
    "first version": [],
    "with content": ["ALTER TABLE cards ADD COLUMN content JSON"],
    "with preferences": [
        "ALTER TABLE cards ADD COLUMN content JSON",
        "ALTER TABLE cards ADD COLUMN other_source_id INTEGER REFERENCES note_sources (id)",
        PREFERENCES_TABLE,
        PREFERENCES_ROW,
    ],
}


@pytest.fixture
def database_file(tmp_path) -> Path:
    return tmp_path / "book_recall.db"


@pytest.fixture
def old_database(database_file) -> Path:
    """A database of the last version before topics."""
    run_sql(database_file, BEFORE_TOPICS_TABLES + before_topics_rows(current_quiz_day()))
    return database_file


def run_sql(database_file: Path, statements: list[str]) -> None:
    with closing(sqlite3.connect(database_file)) as connection, connection:
        for statement in statements:
            connection.execute(statement)


def read_rows(database_file: Path) -> Rows:
    """Every row of every table, by column name."""
    with closing(sqlite3.connect(database_file)) as connection:
        connection.row_factory = sqlite3.Row
        table_names = [
            row["name"] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        ]
        return {
            table_name: [
                dict(row) for row in connection.execute(f"SELECT * FROM {table_name} ORDER BY rowid")
            ]
            for table_name in table_names
        }


def converted(old_rows: Rows) -> Rows:
    """The old rows with the four changes of the conversion, and nothing else changed."""
    new_names = {"books": "topics"}
    new_columns = {"book_id": "topic_id"}
    new_rows = {
        new_names.get(table_name, table_name): [
            {new_columns.get(column, column): value for column, value in row.items()} for row in rows
        ]
        for table_name, rows in old_rows.items()
    }
    for card in new_rows["cards"]:
        if card["kind"] == "compare_books":
            card["kind"] = "compare_topics"
    for preferences in new_rows.get("preferences", []):
        preferences["switched_off_kinds"] = preferences["switched_off_kinds"].replace(
            '"compare_books"', '"compare_topics"'
        )
    return new_rows


def add_color_scheme(rows: Rows) -> None:
    """Settings saved before there were colour schemes get the default one."""
    for preferences in rows["preferences"]:
        preferences["color_scheme"] = "violet"


def add_feedback(rows: Rows) -> None:
    """Answers saved before the LLM's feedback was kept get an empty one."""
    for review in rows["reviews"]:
        review["feedback"] = ""


def add_set_aside(rows: Rows) -> None:
    """Cards saved before cards could be set aside are not, and so have no other answer."""
    for card in rows["cards"]:
        card["set_aside"] = 0
        card["other_answer"] = ""


def add_ai_chosen(rows: Rows) -> None:
    """Cards saved before there were AI-chosen ones are none, and saved settings have them switched on."""
    for source in rows["note_sources"]:
        source["ai_chosen"] = 0
        source["nothing_left"] = 0
    for card in rows["cards"]:
        card["ai_chosen"] = 0
        card["explanation"] = ""
        card["web_url"] = ""
        card["web_title"] = ""
    for preferences in rows["preferences"]:
        preferences["ai_chosen_on"] = 1


def add_categories(rows: Rows) -> None:
    """Topics saved before there were categories have none."""
    for topic in rows["topics"]:
        topic["categories"] = "[]"


def add_token_counts(rows: Rows) -> None:
    """A database from before tokens were counted gets the table, with nothing in it."""
    rows["token_counts"] = []


def add_timeline(rows: Rows) -> None:
    """Notes from before there was a timeline are unread for it, and its table is empty."""
    for topic in rows["topics"]:
        topic["years_error"] = ""
    for source in rows["note_sources"]:
        source["timeline_status"] = ""
        source["timeline_error"] = ""
    rows["timeline_entries"] = []


def start(database_file: Path) -> Engine:
    """What the app and import_cards.py do with the database when they start."""
    engine = make_engine(f"sqlite:///{database_file}")
    try:
        init_db(engine)
    finally:
        engine.dispose()
    return engine


def copies_of(database_file: Path) -> list[str]:
    return sorted(path.name for path in database_file.parent.glob("*before-topics*"))


def test_every_row_is_kept_apart_from_the_new_names(old_database):
    before = read_rows(old_database)
    assert all(before.values()), "Every table should have rows."

    start(old_database)

    expected = converted(before)
    add_color_scheme(expected)
    add_feedback(expected)
    add_set_aside(expected)
    add_ai_chosen(expected)
    add_categories(expected)
    add_token_counts(expected)
    add_timeline(expected)
    assert read_rows(old_database) == expected


@pytest.mark.parametrize("additions", LATER_ADDITIONS.values(), ids=LATER_ADDITIONS.keys())
def test_an_older_version_is_converted_and_updated(database_file, additions):
    run_sql(database_file, FIRST_VERSION_TABLES + FIRST_VERSION_ROWS + SECOND_BOOK_ROWS + additions)
    before = read_rows(database_file)

    start(database_file)

    expected = converted(before)
    for card in expected["cards"]:
        card.setdefault("content", None)
        card.setdefault("other_source_id", None)
        if card["kind"] == "flashcard":
            card["kind"] = "free_text"
    expected.setdefault("preferences", [])
    add_color_scheme(expected)
    add_feedback(expected)
    add_set_aside(expected)
    add_ai_chosen(expected)
    expected["daily_quizzes"] = []
    add_categories(expected)
    add_token_counts(expected)
    add_timeline(expected)
    assert read_rows(database_file) == expected


def test_the_app_goes_on_where_it_was(old_database):
    """Importing quiz.web.app here, after conftest has pointed it at an in-memory database."""
    from quiz.web.app import create_app

    settings = Settings(_env_file=None, database_url=f"sqlite:///{old_database}")
    client = TestClient(create_app(settings=settings, provider=FakeProvider()))

    home = client.get("/").text
    assert re.search(r'stat-number">2</span>\s*<span class="stat-label">day streak', home)
    assert "Continue the quiz (2 of 3)" in home

    question = client.get("/quiz").text
    assert "Card 2 of 3" in question
    assert "Meditations and The Republic" in question

    settings_page = client.get("/settings").text
    assert "Compare across topics" in settings_page
    assert re.search(r'value="compare_topics"\s*>', settings_page), "It should not be ticked."


def schema_of(database_file: Path) -> dict:
    """Columns (without order), keys, indexes and unique constraints of every table."""
    engine = make_engine(f"sqlite:///{database_file}")
    inspector = inspect(engine)
    schema = {
        table_name: {
            "columns": sorted(
                (column["name"], str(column["type"]), column["nullable"], column["default"])
                for column in inspector.get_columns(table_name)
            ),
            "primary key": inspector.get_pk_constraint(table_name)["constrained_columns"],
            "foreign keys": sorted(map(repr, inspector.get_foreign_keys(table_name))),
            "indexes": sorted(map(repr, inspector.get_indexes(table_name))),
            "unique": sorted(map(repr, inspector.get_unique_constraints(table_name))),
        }
        for table_name in inspector.get_table_names()
    }
    engine.dispose()
    return schema


@pytest.mark.parametrize(
    "old_statements",
    [BEFORE_TOPICS_TABLES, FIRST_VERSION_TABLES + FIRST_VERSION_ROWS],
    ids=["last version", "first version"],
)
def test_a_converted_database_is_built_like_a_new_one(database_file, tmp_path, old_statements):
    run_sql(database_file, old_statements)

    start(database_file)
    start(tmp_path / "new.db")

    assert schema_of(database_file) == schema_of(tmp_path / "new.db")
    with closing(sqlite3.connect(database_file)) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_deleting_a_topic_still_deletes_its_cards_comparisons_and_reviews(old_database):
    engine = make_engine(f"sqlite:///{old_database}")
    init_db(engine)

    with make_session_factory(engine)() as db:
        # The other book of the comparison, so the comparison goes with it.
        delete_topic(db, db.get(Topic, 2))
        db.commit()

        assert [card.id for card in db.query(Card)] == [1]
        assert [review.card_id for review in db.query(Review)] == [1]
    engine.dispose()


def test_a_copy_of_the_old_database_is_made_first(old_database):
    before = read_rows(old_database)

    start(old_database)

    assert copies_of(old_database) == ["book_recall.before-topics.db"]
    assert read_rows(old_database.with_name("book_recall.before-topics.db")) == before


def test_the_copy_has_what_is_still_in_the_journal(old_database):
    with closing(sqlite3.connect(old_database)) as other_connection:
        other_connection.execute("PRAGMA journal_mode = WAL")
        other_connection.execute("PRAGMA wal_autocheckpoint = 0")
        with other_connection:
            other_connection.execute("INSERT INTO reviews VALUES (9, 1, 4, 'Last', '2026-12-06 08:00:00')")
        before = read_rows(old_database)
        assert old_database.with_name("book_recall.db-wal").stat().st_size > 0

        start(old_database)

        assert read_rows(old_database.with_name("book_recall.before-topics.db")) == before


def test_an_earlier_copy_is_never_overwritten(old_database):
    earlier_copy = old_database.with_name("book_recall.before-topics.db")
    earlier_copy.write_bytes(b"an earlier copy")

    start(old_database)

    assert earlier_copy.read_bytes() == b"an earlier copy"
    assert copies_of(old_database) == ["book_recall.before-topics-2.db", "book_recall.before-topics.db"]
    assert "books" in read_rows(old_database.with_name("book_recall.before-topics-2.db"))


def test_when_the_copy_fails_nothing_is_changed(old_database, monkeypatch):
    before = read_rows(old_database)

    def copy_half(_database_file: Path, copy_file: Path) -> None:
        copy_file.write_bytes(b"half a copy")
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(copies, "copy_database", copy_half)

    with pytest.raises(migrations.ConversionError, match="disk is full.*Nothing was changed"):
        start(old_database)

    assert read_rows(old_database) == before
    assert copies_of(old_database) == []


@pytest.mark.parametrize("statements_before_failure", range(len(migrations.CONVERSION_STATEMENTS) + 1))
def test_a_failure_between_the_statements_changes_nothing(
    old_database, monkeypatch, statements_before_failure
):
    before = read_rows(old_database)
    statements = list(migrations.CONVERSION_STATEMENTS)
    statements.insert(statements_before_failure, "SELECT * FROM no_such_table")

    with monkeypatch.context() as patch:
        patch.setattr(migrations, "CONVERSION_STATEMENTS", tuple(statements))
        with pytest.raises(migrations.ConversionError, match="no_such_table"):
            start(old_database)

    assert read_rows(old_database) == before
    assert copies_of(old_database) == []

    start(old_database)

    expected = converted(before)
    add_color_scheme(expected)
    add_feedback(expected)
    add_set_aside(expected)
    add_ai_chosen(expected)
    add_categories(expected)
    add_token_counts(expected)
    add_timeline(expected)
    assert read_rows(old_database) == expected


def test_while_something_else_is_writing_the_start_fails(old_database, monkeypatch):
    monkeypatch.setattr(migrations, "BUSY_TIMEOUT_SECONDS", 0.1)
    before = read_rows(old_database)

    with closing(sqlite3.connect(old_database, isolation_level=None)) as other_connection:
        other_connection.execute("BEGIN IMMEDIATE")

        with pytest.raises(migrations.ConversionError, match="locked.*Nothing was changed"):
            start(old_database)

    assert read_rows(old_database) == before
    assert copies_of(old_database) == []


def test_a_second_start_changes_nothing(old_database):
    start(old_database)
    after_first_start = read_rows(old_database)

    start(old_database)

    assert read_rows(old_database) == after_first_start
    assert copies_of(old_database) == ["book_recall.before-topics.db"]


def test_a_new_database_gets_no_copy(database_file):
    start(database_file)
    start(database_file)

    assert "topics" in read_rows(database_file)
    assert "books" not in read_rows(database_file)
    assert copies_of(database_file) == []


def test_a_start_killed_during_the_copy_leaves_no_broken_copy_behind(old_database, monkeypatch):
    before = read_rows(old_database)

    def copy_half_and_be_killed(_database_file: Path, copy_file: Path) -> None:
        copy_file.write_bytes(b"half a copy")
        copy_file.with_name(f"{copy_file.name}-journal").write_bytes(b"half a journal")
        # Not an Exception, so nothing is cleared away, as when the process is killed.
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(copies, "copy_database", copy_half_and_be_killed)
        with pytest.raises(KeyboardInterrupt):
            start(old_database)

    # Nothing has the name of a finished copy.
    assert copies_of(old_database) == [
        "book_recall.before-topics-unfinished.db",
        "book_recall.before-topics-unfinished.db-journal",
    ]

    start(old_database)

    assert copies_of(old_database) == ["book_recall.before-topics.db"]
    assert read_rows(old_database.with_name("book_recall.before-topics.db")) == before


@pytest.mark.parametrize("starts_before", [0, 1], ids=["new", "converted"])
def test_a_database_that_needs_nothing_can_be_written_to_by_others(
    old_database, database_file, monkeypatch, starts_before
):
    if starts_before:
        start(old_database)
    else:
        database_file.unlink()
        start(database_file)
    monkeypatch.setattr(migrations, "BUSY_TIMEOUT_SECONDS", 0.1)

    with closing(sqlite3.connect(database_file, isolation_level=None)) as other_connection:
        other_connection.execute("BEGIN IMMEDIATE")

        migrations.convert_books_to_topics(database_file)


def test_two_starts_at_once_convert_only_once(old_database, monkeypatch):
    table_names = migrations.table_names

    def let_the_other_start_go_first(connection: sqlite3.Connection) -> set[str]:
        tables = table_names(connection)
        monkeypatch.setattr(migrations, "table_names", table_names)
        migrations.convert_books_to_topics(old_database)
        return tables

    monkeypatch.setattr(migrations, "table_names", let_the_other_start_go_first)

    start(old_database)

    assert copies_of(old_database) == ["book_recall.before-topics.db"]


def test_foreign_keys_follow_also_where_sqlite_leaves_them_by_default(old_database, monkeypatch):
    """Apple's SQLite has legacy_alter_table on."""
    connect = sqlite3.connect

    def connect_like_apple(*args, **kwargs) -> sqlite3.Connection:
        connection = connect(*args, **kwargs)
        connection.execute("PRAGMA legacy_alter_table = ON")
        return connection

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", connect_like_apple)
        start(old_database)

    with closing(sqlite3.connect(old_database)) as connection:
        for table_name in ["note_sources", "cards"]:
            referred_tables = [row[2] for row in connection.execute(f"PRAGMA foreign_key_list({table_name})")]
            assert "topics" in referred_tables
            assert "books" not in referred_tables


def test_an_empty_books_table_next_to_topics_is_left_alone(old_database):
    """An older version creates one when it is started on a converted database, and then stops."""
    start(old_database)
    old_database.with_name("book_recall.before-topics.db").unlink()
    run_sql(old_database, [BEFORE_TOPICS_TABLES[0]])
    before = read_rows(old_database)

    start(old_database)

    assert read_rows(old_database) == before
    assert before["books"] == []
    assert copies_of(old_database) == []
