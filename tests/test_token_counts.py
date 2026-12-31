"""The tokens used per role, kept in the database. A count may be lost, but must never get in the way."""

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from quiz.db import init_db, make_engine, make_session_factory
from quiz.llm.base import ignore_tokens
from quiz.models import ModelRole
from quiz.token_counts import add_tokens, load_token_counts, token_counter

CARDS = ModelRole.CARD_MAKER
ANSWERS = ModelRole.ANSWER_CHECKER


@pytest.fixture
def database_file(tmp_path) -> Path:
    database_file = tmp_path / "daily_recall.db"
    engine = make_engine(f"sqlite:///{database_file}")
    init_db(engine)
    engine.dispose()
    return database_file


def run_sql(database_file: Path, statement: str) -> None:
    with closing(sqlite3.connect(database_file)) as connection, connection:
        connection.execute(statement)


def saved(database_file: Path) -> dict[str, tuple[int, int, date]]:
    engine = make_engine(f"sqlite:///{database_file}")
    with make_session_factory(engine)() as db:
        counts = {
            role: (count.tokens_read, count.tokens_written, count.since)
            for role, count in load_token_counts(db).items()
        }
    engine.dispose()
    return counts


def test_the_first_count_has_the_date_of_today(database_file):
    assert saved(database_file) == {}

    add_tokens(database_file, CARDS, 100, 20)

    assert saved(database_file) == {CARDS: (100, 20, date.today())}


def test_the_next_count_adds_up_and_keeps_the_date(database_file):
    add_tokens(database_file, CARDS, 100, 20)
    run_sql(database_file, "UPDATE token_counts SET since = '2025-12-30'")

    add_tokens(database_file, CARDS, 5, 0)
    add_tokens(database_file, CARDS, 0, 7)

    assert saved(database_file) == {CARDS: (105, 27, date(2025, 12, 30))}


def test_the_two_roles_are_counted_apart(database_file):
    add_tokens(database_file, CARDS, 100, 20)
    add_tokens(database_file, ANSWERS, 3, 4)

    assert saved(database_file) == {CARDS: (100, 20, date.today()), ANSWERS: (3, 4, date.today())}


def test_counts_from_several_threads_never_raise_or_count_too_much(database_file):
    # Saved before the threads start: when they all get in each other's way, all of their counts are lost.
    add_tokens(database_file, CARDS, 10, 1)

    with ThreadPoolExecutor(max_workers=8) as threads:
        # list() raises what one of them raised.
        list(threads.map(lambda _: add_tokens(database_file, CARDS, 10, 1), range(200)))

    tokens_read, tokens_written, _ = saved(database_file)[CARDS]
    # Some may be lost, as none waits for another, but what is there was counted once.
    assert 1 <= tokens_written <= 201
    assert tokens_read == 10 * tokens_written


@pytest.mark.parametrize(
    "statements",
    [["BEGIN IMMEDIATE"], ["BEGIN", "SELECT * FROM token_counts"]],
    ids=["another one writes", "another one reads"],
)
def test_a_busy_database_loses_the_count_at_once(database_file, statements, caplog):
    add_tokens(database_file, CARDS, 1, 1)

    with closing(sqlite3.connect(database_file, isolation_level=None)) as other_connection:
        for statement in statements:
            other_connection.execute(statement).fetchall()
        started_at = time.monotonic()

        add_tokens(database_file, CARDS, 100, 20)

        assert time.monotonic() - started_at < 0.5

    assert saved(database_file) == {CARDS: (1, 1, date.today())}
    assert "database is locked" in caplog.text

    add_tokens(database_file, CARDS, 100, 20)
    assert saved(database_file) == {CARDS: (101, 21, date.today())}


def test_without_the_table_nothing_is_raised(database_file, caplog):
    run_sql(database_file, "DROP TABLE token_counts")

    add_tokens(database_file, CARDS, 100, 20)

    assert "no such table" in caplog.text


def test_a_number_that_is_too_big_is_not_raised(database_file):
    add_tokens(database_file, CARDS, 2**70, 20)

    assert saved(database_file) == {}


def test_a_file_that_can_not_be_opened_is_not_raised(tmp_path):
    add_tokens(tmp_path / "no such folder" / "daily_recall.db", CARDS, 100, 20)


def test_two_zeros_save_nothing(database_file):
    add_tokens(database_file, CARDS, 0, 0)

    assert saved(database_file) == {}


def test_a_counter_counts_for_its_role(database_file):
    token_counter(database_file, ANSWERS)(100, 20)

    assert saved(database_file) == {ANSWERS: (100, 20, date.today())}


def test_without_a_database_file_nothing_is_counted():
    assert token_counter(None, CARDS) is ignore_tokens
