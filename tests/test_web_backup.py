"""Downloading everything as one file in Settings."""

import re
import sqlite3
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from quiz.models import Base, DailyQuiz, Preferences, Rating, Review, StudyDay
from quiz.web.routes import backup as backup_routes
from tests.factories import make_example_card


@pytest.fixture
def database_file(web_app) -> Path:
    return web_app.state.database_file


@pytest.fixture
def temporary_folder(tmp_path, monkeypatch) -> Path:
    """Where the app's temporary files go during the test."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def fill_every_table(web_db) -> None:
    card = make_example_card(web_db, "multiple_choice")
    web_db.add(Review(card=card, rating=Rating.GOOD, answer_text="Nineveh"))
    web_db.add(StudyDay(day=date(2026, 12, 29), cards_reviewed=1))
    web_db.add(DailyQuiz(day=date(2026, 12, 29), card_ids=[card.id], cards_done=1))
    web_db.add(Preferences(questions_per_day=7, switched_off_kinds=[], color_scheme="ocean"))
    web_db.commit()


def read_rows(database_file: Path) -> dict[str, list[tuple]]:
    with closing(sqlite3.connect(database_file)) as connection:
        return {
            table.name: connection.execute(f"SELECT * FROM {table.name} ORDER BY rowid").fetchall()
            for table in Base.metadata.sorted_tables
        }


def download(client, folder: Path) -> Path:
    response = client.get("/settings/backup")
    assert response.status_code == 200
    downloaded_file = folder / "downloaded.db"
    downloaded_file.write_bytes(response.content)
    return downloaded_file


def test_the_downloaded_file_has_every_row(client, web_db, database_file, tmp_path):
    fill_every_table(web_db)

    downloaded_file = download(client, tmp_path)

    rows = read_rows(downloaded_file)
    assert all(rows.values()), "Every table should have rows."
    assert rows == read_rows(database_file)
    with closing(sqlite3.connect(downloaded_file)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert connection.execute("PRAGMA user_version").fetchone() == (1,)


def test_the_name_of_the_download_has_the_date_of_today(client):
    response = client.get("/settings/backup")

    name = f"daily-recall-backup-{date.today().isoformat()}.db"
    assert response.headers["content-disposition"] == f'attachment; filename="{name}"'


def test_a_download_during_a_save_has_what_was_there_before_it(client, web_db, database_file, tmp_path):
    fill_every_table(web_db)
    before = read_rows(database_file)

    with closing(sqlite3.connect(database_file, isolation_level=None)) as saving:
        saving.execute("BEGIN IMMEDIATE")
        saving.execute("UPDATE topics SET title = 'Half saved'")
        saving.execute("INSERT INTO study_days VALUES ('2026-01-01', 1)")

        downloaded_file = download(client, tmp_path)

        saving.execute("ROLLBACK")

    assert read_rows(downloaded_file) == before


def test_nothing_of_the_download_is_left_behind(client, temporary_folder, database_file, tmp_path):
    database_folder_before = sorted(database_file.parent.iterdir())

    client.get("/settings/backup")

    assert list(temporary_folder.iterdir()) == []
    assert sorted(database_file.parent.iterdir()) == database_folder_before


def test_a_download_that_fails_says_why(client, temporary_folder, monkeypatch):
    def copy_half(_database_file: Path, copy_file: Path) -> None:
        copy_file.write_bytes(b"half a copy")
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(backup_routes, "copy_database", copy_half)

    response = client.get("/settings/backup")

    assert response.status_code == 500
    assert response.text == "The backup could not be made: database or disk is full."
    assert list(temporary_folder.iterdir()) == []


def test_settings_ends_with_the_backup_panel(client):
    page = client.get("/settings").text

    assert "<h2>Backup</h2>" in page
    assert re.search(r'<a class="button" href="/settings/backup">Download backup</a>', page)
    assert "Your API keys are not in it: they stay where the app is installed." in " ".join(page.split())
    # Outside the settings form, after the other panels.
    assert page.index("<h2>Backup</h2>") > page.index("<h2>LLM</h2>") > page.index("</form>")
