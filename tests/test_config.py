"""Which database file is used when DATABASE_URL is not set (quiz/config.py)."""

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from quiz.config import Settings
from quiz.llm.fake import FakeProvider
from tests.old_databases import BEFORE_TOPICS_TABLES, before_topics_rows

EXAMPLE_ENV_FILE = Path(__file__).resolve().parent.parent / ".env.example"


@pytest.fixture
def data_dir(tmp_path, monkeypatch) -> Path:
    """The data folder of a project in which nothing is configured, and which is the working directory."""
    # Importing builds an app, so it happens while DATABASE_URL still points to the in-memory database.
    import quiz.web.app  # noqa: F401

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL")
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


@pytest.mark.parametrize(
    ("existing_files", "used_file"),
    [
        ([], "daily_recall.db"),
        (["book_recall.db"], "book_recall.db"),
        (["book_recall.db", "daily_recall.db"], "daily_recall.db"),
    ],
    ids=["new installation", "only the old file", "both files"],
)
def test_the_default_database_file(data_dir, existing_files, used_file):
    for name in existing_files:
        (data_dir / name).touch()

    assert Settings(_env_file=None).database_url == f"sqlite:///data/{used_file}"


def test_a_database_url_that_is_set_wins(data_dir, monkeypatch):
    (data_dir / "book_recall.db").touch()
    monkeypatch.setenv("DATABASE_URL", "sqlite:///elsewhere.db")

    assert Settings(_env_file=None).database_url == "sqlite:///elsewhere.db"


def test_an_old_database_in_the_default_place_is_found_and_converted(data_dir):
    from quiz.web.app import create_app

    old_file = data_dir / "book_recall.db"
    with closing(sqlite3.connect(old_file)) as connection, connection:
        for statement in BEFORE_TOPICS_TABLES + before_topics_rows(today=date(2026, 12, 6)):
            connection.execute(statement)

    create_app(settings=Settings(_env_file=None), provider=FakeProvider())

    with closing(sqlite3.connect(old_file)) as connection:
        titles = connection.execute("SELECT title FROM topics ORDER BY id").fetchall()
        card_count = connection.execute("SELECT count(*) FROM cards").fetchone()[0]
    assert titles == [("Meditations",), ("The Republic",)]
    assert card_count == 4
    assert not (data_dir / "daily_recall.db").exists()


def test_a_copy_of_the_example_settings_uses_ollama_on_the_same_computer(data_dir, monkeypatch):
    for variable in ["LLM_PROVIDER", "OLLAMA_URL"]:
        monkeypatch.delenv(variable, raising=False)

    settings = Settings(_env_file=EXAMPLE_ENV_FILE)

    assert settings.llm_provider == "ollama"
    assert settings.ollama_url == "http://localhost:11434"
    assert settings.database_url == "sqlite:///data/daily_recall.db"
