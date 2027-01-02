"""Downloading everything as one file in Settings, and putting such a file back."""

import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from html import unescape
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Column, select

from quiz import backup, copies
from quiz.config import Settings
from quiz.copies import saved_copies
from quiz.generation.background import start_thread
from quiz.generation.job import run_generation
from quiz.library import delete_note_source
from quiz.llm.fake import FakeProvider
from quiz.migrations import DATABASE_VERSION
from quiz.models import (
    Base,
    Card,
    DailyQuiz,
    ModelRole,
    NoteSource,
    Preferences,
    Rating,
    Review,
    StudyDay,
    TimelineEntry,
    TimelineStatus,
    TokenCount,
    Topic,
    utc_now,
)
from quiz.web.helpers import TEMPLATES_DIR
from quiz.web.routes import backup as backup_routes
from tests.database_files import rows_of
from tests.factories import make_card, make_example_card, make_source, make_topic
from tests.held_job import HeldJob
from tests.quiz_page import start_quiz


@pytest.fixture
def database_file(web_app) -> Path:
    return web_app.state.database_file


def fill_every_table(web_db) -> None:
    """Rows in every table, and in every column a value that is not its default: a restore that leaves a
    column out puts the default there.
    """
    card = make_example_card(web_db, "multiple_choice")
    notes = card.source
    notes.topic.categories = ["history"]
    notes.topic.years_error = "The search for years broke off."
    notes.sections_total, notes.sections_done = 3, 2
    notes.error = "One section was skipped."
    notes.timeline_status = TimelineStatus.READ
    notes.timeline_error = "The reading for the timeline broke off."
    notes.timeline_entries = [
        TimelineEntry(
            kind="ruled",
            group_name="Kings",
            name="Ashur",
            when_text="about 612 BC",
            start_year=-612,
            end_year=-609,
            precision="about",
            quote="Ashur was king.",
            web_url="https://example.com/kings",
            web_title="List of kings",
            looked_up=True,
        )
    ]
    ai_chosen_notes = make_source(web_db, notes.topic, ai_chosen=True)
    ai_chosen_notes.nothing_left = True
    # Removed, so it does not count as a card of the quiz.
    removed = make_card(
        web_db,
        ai_chosen_notes,
        content={"other_quote": "It fell."},
        other_source=notes,
        ai_chosen=True,
        explanation="Why it matters.",
        web_url="https://example.com/fall",
        web_title="The fall",
        review_count=2,
        suspended=True,
    )
    removed.set_aside, removed.other_answer = True, "Another answer."
    web_db.add(Review(card=card, rating=Rating.GOOD, answer_text="Nineveh", feedback="Well done."))
    web_db.add(StudyDay(day=date(2026, 12, 29), cards_reviewed=1))
    web_db.add(DailyQuiz(day=date(2026, 12, 29), card_ids=[card.id], cards_done=1))
    web_db.add(
        Preferences(questions_per_day=7, switched_off_kinds=[], color_scheme="ocean", ai_chosen_on=False)
    )
    web_db.add(
        TokenCount(role=ModelRole.CARD_MAKER, tokens_read=100, tokens_written=20, since=date(2026, 12, 29))
    )
    web_db.commit()


def values_of_an_unfilled_column(database_file: Path, column: Column) -> list[object]:
    """What a row has in this column when nothing filled it: the default of the database, or of the app."""
    with closing(sqlite3.connect(database_file)) as connection:
        query = "SELECT dflt_value FROM pragma_table_info(?) WHERE name = ?"
        (in_database,) = connection.execute(query, (column.table.name, column.name)).fetchone()
        values = [connection.execute(f"SELECT {in_database or 'NULL'}").fetchone()[0]]
    if column.default is not None and column.default.is_scalar:
        values.append(column.default.arg)
    return values


def test_every_column_gets_a_value_that_is_not_its_default(web_db, database_file):
    """So the tests that compare rows notice a restore that leaves a column out, also one added later."""
    fill_every_table(web_db)

    rows = rows_of(database_file)

    only_defaults = []
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            # A key has no default to differ from: it is what tells the rows apart.
            if column.primary_key:
                continue
            unfilled = values_of_an_unfilled_column(database_file, column)
            if all(row[column.name] in unfilled for row in rows[table.name]):
                only_defaults.append(f"{table.name}.{column.name}")
    assert only_defaults == []


def download(client, folder: Path) -> Path:
    response = client.get("/settings/backup")
    assert response.status_code == 200
    downloaded_file = folder / "downloaded.db"
    downloaded_file.write_bytes(response.content)
    return downloaded_file


def test_the_downloaded_file_has_every_row(client, web_db, database_file, tmp_path):
    fill_every_table(web_db)

    downloaded_file = download(client, tmp_path)

    rows = rows_of(downloaded_file)
    assert all(rows.values()), "Every table should have rows."
    assert rows == rows_of(database_file)
    with closing(sqlite3.connect(downloaded_file)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert connection.execute("PRAGMA user_version").fetchone() == (DATABASE_VERSION,)


def test_the_name_of_the_download_has_the_date_of_today(client):
    response = client.get("/settings/backup")

    name = f"daily-recall-backup-{date.today().isoformat()}.db"
    assert response.headers["content-disposition"] == f'attachment; filename="{name}"'


def test_a_download_during_a_save_has_what_was_there_before_it(client, web_db, database_file, tmp_path):
    fill_every_table(web_db)
    before = rows_of(database_file)

    with closing(sqlite3.connect(database_file, isolation_level=None)) as saving:
        saving.execute("BEGIN IMMEDIATE")
        saving.execute("UPDATE topics SET title = 'Half saved'")
        saving.execute("INSERT INTO study_days VALUES ('2026-01-01', 1)")

        downloaded_file = download(client, tmp_path)

        saving.execute("ROLLBACK")

    assert rows_of(downloaded_file) == before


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


def test_settings_ends_with_the_backup_panels(client):
    page = client.get("/settings").text

    assert "<h2>Backup</h2>" in page
    assert re.search(r'<a class="button" href="/settings/backup">Download backup</a>', page)
    assert "Your API keys are not in it: they stay where the app is installed." in " ".join(page.split())
    # Outside the settings form, after the other panels.
    assert page.index("<h2>Backup</h2>") > page.index("<h2>LLM</h2>") > page.index("</form>")


# --- Restoring -------------------------------------------------------------------------------------------

NOT_A_BACKUP = "This file is not a backup of Daily Recall."
NOT_WAITING = "This backup is no longer waiting here. Choose it again."
BUSY = "Your notes are being read or cards are being made. Wait until that is done, then try again."
CHOOSE_A_FILE = "Choose a backup file first."
RESTORED = "Your backup is restored. What was here before is under Earlier copies."
ALREADY_RESTORED = "This backup was already restored. To restore it again, choose it again."


def shown_text(page: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", "", page).split())


def upload(client, data: bytes):
    return client.post("/settings/restore", files={"backup_file": ("backup.db", data)})


def token_of(response) -> str:
    assert response.status_code == 200, response.text
    return re.search(r'name="token" value="([^"]+)"', response.text).group(1)


def confirm(client, token: str):
    return client.post("/settings/restore/confirm", data={"token": token}, follow_redirects=False)


def restore(client, data: bytes) -> None:
    response = confirm(client, token_of(upload(client, data)))
    assert response.status_code == 303, response.text
    assert response.headers["location"] == "/settings?restored=true"


def backup_of(client) -> bytes:
    response = client.get("/settings/backup")
    assert response.status_code == 200
    return response.content


def change_everything(web_db) -> None:
    web_db.query(Review).delete()
    web_db.query(StudyDay).delete()
    web_db.query(DailyQuiz).delete()
    web_db.query(Card).delete()
    web_db.query(NoteSource).delete()
    web_db.query(Topic).delete()
    web_db.query(Preferences).update({"color_scheme": "night", "questions_per_day": 3})
    make_topic(web_db, title="Another topic")
    web_db.commit()


def copy_files(database_file: Path) -> list[str]:
    return [copy.file.name for copy in saved_copies(database_file)]


def assert_refused(response, message: str) -> None:
    assert response.status_code == 400
    assert "<h1>Restore a backup</h1>" in response.text
    assert message in unescape(response.text)
    assert 'action="/settings/restore"' in response.text


def test_the_panel_has_a_form_to_restore_a_backup(client):
    page = client.get("/settings").text

    assert "<h2>Restore a backup</h2>" in page
    assert "This replaces everything in the app. You first see what is in the file." in page
    assert 'action="/settings/restore" enctype="multipart/form-data"' in page
    file_field = re.search(r'<input[^>]*type="file"[^>]*>', page).group(0)
    # An iPhone may grey out files with an ending it does not know.
    assert "accept" not in file_field
    # A panel of its own, after the one to download.
    between = page[page.index("Download backup") : page.index("<h2>Restore a backup</h2>")]
    assert re.search(r'</section>\s*<section class="panel">', between)
    assert "Earlier copies" not in page
    assert RESTORED not in page


def test_the_restore_button_is_as_wide_as_its_text(client):
    """Like "Download backup". A stacked form would make it as wide as the page."""
    style_sheet = client.get("/static/style.css").text

    assert '<button class="button button-fit" type="submit">Check this backup' in client.get("/settings").text
    assert ".button-fit {\n  align-self: flex-start;" in style_sheet


def test_download_change_everything_and_restore(client, web_db, database_file):
    fill_every_table(web_db)
    data = backup_of(client)
    rows = rows_of(database_file)
    change_everything(web_db)
    assert rows_of(database_file) != rows

    restore(client, data)

    assert rows_of(database_file) == rows
    assert RESTORED in shown_text(client.get("/settings?restored=true").text)
    assert 'data-scheme="ocean"' in client.get("/settings").text


def test_a_backup_of_one_app_goes_into_a_new_one(client, web_db, database_file, tmp_path, fake_provider):
    fill_every_table(web_db)
    # Bigger than what a form field that is not a file may be.
    web_db.add(Topic(title="Large", author="a" * 2_000_000))
    web_db.commit()
    data = backup_of(client)

    from quiz.web.app import create_app

    other_file = tmp_path / "other" / "another name.sqlite"
    settings = Settings(_env_file=None, database_url=f"sqlite:///{other_file}")
    other_client = TestClient(create_app(settings, fake_provider, run_jobs_in_background=False))
    restore(other_client, data)

    assert rows_of(other_file) == rows_of(database_file)


def test_the_confirmation_shows_both_sides_and_changes_nothing(client, web_db, database_file):
    fill_every_table(web_db)
    data = backup_of(client)
    change_everything(web_db)
    card = make_example_card(web_db, "free_text")
    for _ in range(2):
        web_db.add(Review(card=card, rating=Rating.GOOD, reviewed_at=utc_now() - timedelta(days=1)))
    web_db.commit()
    rows = rows_of(database_file)
    files = sorted(database_file.parent.iterdir())

    page = upload(client, data).text

    assert "<h1>Replace everything?</h1>" in page
    text = shown_text(page)
    assert "Now in the app: 2 topics, 1 card, 2 answers. Last answer: Yesterday." in text
    assert "In the backup: 1 topic, 1 card, 1 answer. Last answer: Today." in text
    assert "Everything in the app is replaced by the backup, including your settings." in text
    assert "The app first saves a copy of what is there now." in text
    assert re.search(
        r'<button class="button button-danger button-big"[^>]*>Replace everything</button>', page
    )
    assert '<a class="button button-big" href="/settings">Cancel</a>' in page
    assert rows_of(database_file) == rows
    assert sorted(database_file.parent.iterdir()) == files


def test_a_side_without_answers_says_so(client):
    page = upload(client, backup_of(client)).text

    assert "Now in the app: 0 topics, 0 cards, 0 answers. No answers yet." in shown_text(page)


@pytest.mark.parametrize(
    "request_parts",
    [
        {},
        {"data": {"backup_file": ""}},
        # What a browser sends when no file is chosen.
        {
            "content": b'--x\r\nContent-Disposition: form-data; name="backup_file"; filename=""\r\n'
            b"Content-Type: application/octet-stream\r\n\r\n\r\n--x--\r\n",
            "headers": {"content-type": "multipart/form-data; boundary=x"},
        },
    ],
    ids=["no field", "empty field", "no file chosen"],
)
def test_no_file_chosen(client, request_parts):
    assert_refused(client.post("/settings/restore", **request_parts), CHOOSE_A_FILE)


def app_state(web_db, database_file) -> tuple:
    web_db.rollback()
    return rows_of(database_file), sorted(path.name for path in database_file.parent.iterdir())


@pytest.mark.parametrize(
    "refusal, message",
    [
        ("too big", "This file is too big to be a backup of Daily Recall."),
        ("not SQLite", NOT_A_BACKUP),
        ("newer", "This backup is from a newer version of Daily Recall. Update the app first."),
        ("damaged", "This backup is damaged and can't be used."),
        ("disk full", "The backup could not be restored: database or disk is full. Nothing was changed."),
    ],
)
def test_a_refused_file_changes_nothing(
    client, web_db, database_file, tmp_path, monkeypatch, temporary_folder, refusal, message
):
    fill_every_table(web_db)
    data = backup_of(client)
    before = app_state(web_db, database_file)
    if refusal == "too big":
        monkeypatch.setattr(backup, "MAX_BACKUP_BYTES", 1000)
    elif refusal == "not SQLite":
        data = b"Notes"
    elif refusal == "newer":
        # The number is at byte 60 of the file.
        data = data[:60] + (99).to_bytes(4) + data[64:]
    elif refusal == "damaged":
        data = data[: len(data) // 2]
    else:

        def fill_the_disk(_database_file: Path, _copy_file: Path) -> None:
            raise OSError("database or disk is full")

        monkeypatch.setattr(copies, "copy_database", fill_the_disk)
        data = data[:60] + (0).to_bytes(4) + data[64:]

    response = upload(client, data)

    assert_refused(response, message)
    assert app_state(web_db, database_file) == before
    assert list(temporary_folder.iterdir()) == []


@pytest.mark.parametrize("token", ["", "wrong", "wróng"], ids=["missing", "wrong", "with an accent"])
def test_a_wrong_token_is_refused(client, web_db, database_file, token):
    fill_every_table(web_db)
    upload(client, backup_of(client))
    before = app_state(web_db, database_file)

    assert_refused(confirm(client, token), NOT_WAITING)
    assert app_state(web_db, database_file) == before


def test_without_a_checked_backup_no_token_will_do(client):
    """As after a restart of the app."""
    assert_refused(client.post("/settings/restore/confirm"), NOT_WAITING)


def test_a_newly_checked_backup_takes_the_place_of_the_one_before(client, web_app, temporary_folder):
    data = backup_of(client)
    first_token = token_of(upload(client, data))
    second_token = token_of(upload(client, data))

    assert len(list(temporary_folder.iterdir())) == 1
    assert_refused(confirm(client, first_token), NOT_WAITING)
    assert confirm(client, second_token).status_code == 303


def test_a_second_tap_restores_nothing_and_says_so(client, web_db, database_file):
    fill_every_table(web_db)
    token = token_of(upload(client, backup_of(client)))

    first = confirm(client, token)
    change_everything(web_db)
    rows = rows_of(database_file)
    second = confirm(client, token)

    assert (first.status_code, second.status_code) == (303, 303)
    assert second.headers["location"] == "/settings?restored=again"
    assert rows_of(database_file) == rows
    assert len(copy_files(database_file)) == 1
    page = shown_text(client.get(second.headers["location"]).text)
    assert ALREADY_RESTORED in page
    assert RESTORED not in page


@pytest.mark.parametrize("address", ["/settings", "/settings?restored=unknown", "/settings?restored="])
def test_settings_says_nothing_about_restoring_otherwise(client, address):
    response = client.get(address)

    assert response.status_code == 200
    assert RESTORED not in shown_text(response.text)
    assert ALREADY_RESTORED not in shown_text(response.text)


def test_the_checked_backup_is_removed_right_after_the_restore(client, temporary_folder):
    token = token_of(upload(client, backup_of(client)))
    assert len(list(temporary_folder.iterdir())) == 1

    confirm(client, token)

    assert list(temporary_folder.iterdir()) == []


def test_a_waiting_backup_is_removed_when_the_app_stops(web_app, temporary_folder):
    with TestClient(web_app) as client:
        token_of(upload(client, backup_of(client)))
        assert len(list(temporary_folder.iterdir())) == 1

    assert list(temporary_folder.iterdir()) == []


def test_two_taps_at_the_same_moment_restore_once(client, web_db, database_file, monkeypatch):
    fill_every_table(web_db)
    token = token_of(upload(client, backup_of(client)))
    make_copy = backup.make_copy

    def copy_slowly(*args):
        time.sleep(0.3)
        return make_copy(*args)

    monkeypatch.setattr(backup, "make_copy", copy_slowly)

    with ThreadPoolExecutor() as taps:
        responses = list(taps.map(lambda _: confirm(client, token), range(2)))

    assert [response.status_code for response in responses] == [303, 303]
    assert len(copy_files(database_file)) == 1


def test_a_failed_restore_says_so_and_can_be_tried_again(client, web_db, database_file, monkeypatch):
    fill_every_table(web_db)
    token = token_of(upload(client, backup_of(client)))
    change_everything(web_db)
    before = app_state(web_db, database_file)

    def fill_the_disk(_database_file: Path, _copy_file: Path) -> None:
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as patch:
        patch.setattr(copies, "copy_database", fill_the_disk)
        response = confirm(client, token)

    message = "The backup could not be restored: database or disk is full. Nothing was changed."
    assert_refused(response, message)
    assert app_state(web_db, database_file) == before

    assert confirm(client, token).status_code == 303


@pytest.mark.parametrize("notes_are_deleted", [False, True], ids=["notes there", "notes just deleted"])
def test_while_cards_are_being_made_nothing_is_restored(
    client, web_db, web_app, database_file, notes_are_deleted
):
    fill_every_table(web_db)
    token = token_of(upload(client, backup_of(client)))
    source = web_db.scalars(select(NoteSource)).first()
    held = HeldJob()

    def wait_for_the_test() -> FakeProvider:
        held.wait()
        return FakeProvider()

    source_id = source.id
    with held.released_at_the_end():
        args = (web_app.state.session_factory, wait_for_the_test, FakeProvider, source_id)
        start_thread(run_generation, args, key=source_id)
        try:
            if notes_are_deleted:
                delete_note_source(web_db, source)
                web_db.commit()
            before = app_state(web_db, database_file)

            response = confirm(client, token)

            assert_refused(response, BUSY)
            assert app_state(web_db, database_file) == before
        finally:
            if not notes_are_deleted:
                delete_note_source(web_db, web_db.get(NoteSource, source_id))
                web_db.commit()

    assert confirm(client, token).status_code == 303


def test_earlier_copies_are_listed_and_can_be_gone_back_to(client, web_db, database_file):
    fill_every_table(web_db)
    data = backup_of(client)
    change_everything(web_db)
    rows_before_restore = rows_of(database_file)
    restore(client, data)

    page = client.get("/settings").text

    [copy_name] = copy_files(database_file)
    assert "<summary>Earlier copies (1)</summary>" in page
    assert "Made by the app itself, on this device." in page
    made_at = saved_copies(database_file)[0].made_at
    assert f"{made_at.day} {made_at:%B}, {made_at:%H:%M} &middot; before a restore" in page
    assert f'name="copy_name" value="{copy_name}"' in page
    assert "Go back to this copy" in page

    response = client.post("/settings/restore-copy", data={"copy_name": copy_name})

    assert "<h1>Replace everything?</h1>" in response.text
    text = shown_text(response.text)
    assert "In the copy: 1 topic, 0 cards, 0 answers." in text
    assert "Everything in the app is replaced by the copy, including your settings." in text
    assert "In the backup" not in text
    assert confirm(client, token_of(response)).status_code == 303
    assert rows_of(database_file) == rows_before_restore
    assert "<summary>Earlier copies (2)</summary>" in client.get("/settings").text


def test_a_copy_from_before_an_update_is_listed_with_its_reason_and_year(client, database_file):
    copy_file = database_file.with_name("test.before-update-2025-01-05-090700.db")
    copy_file.write_bytes(database_file.read_bytes())

    assert "5 January 2025, 09:07 &middot; before an update" in client.get("/settings").text


@pytest.mark.parametrize(
    "copy_name",
    ["", "../x.db", "test.db", "../test.db", "test.before-update-2026-12-30-141205.db", "OUTSIDE"],
    ids=["none", "outside", "the database", "the database again", "not there", "a full path"],
)
def test_a_copy_that_is_not_in_the_list_is_refused(client, web_db, database_file, tmp_path, copy_name):
    fill_every_table(web_db)
    # A good database outside the folder of the app's database, so only the name can refuse it.
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "test.before-update-2026-01-01-120000.db").write_bytes(database_file.read_bytes())
    (database_file.parent / "x.db").write_bytes(database_file.read_bytes())
    if copy_name == "OUTSIDE":
        copy_name = str(outside / "test.before-update-2026-01-01-120000.db")
    before = app_state(web_db, database_file)

    response = client.post("/settings/restore-copy", data={"copy_name": copy_name})

    assert_refused(response, "That copy is not there any more.")
    assert app_state(web_db, database_file) == before


def test_a_damaged_copy_is_refused(client, database_file):
    copy_file = database_file.with_name("test.before-update-2026-01-01-120000.db")
    copy_file.write_bytes(database_file.read_bytes()[:5000])

    response = client.post("/settings/restore-copy", data={"copy_name": copy_file.name})

    assert_refused(response, "This backup is damaged and can't be used.")


def test_text_from_a_backup_is_shown_as_text(client, web_db):
    fill_every_table(web_db)
    web_db.scalars(select(Topic)).first().title = "<script>alert(1)</script>"
    web_db.commit()
    data = backup_of(client)
    change_everything(web_db)

    restore(client, data)

    page = client.get("/topics").text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<script>alert(1)" not in page


def test_no_template_turns_escaping_off():
    for template in TEMPLATES_DIR.rglob("*.html"):
        assert not re.search(r"\|\s*safe\b|autoescape", template.read_text()), template.name


def test_an_old_quiz_page_shows_the_current_card_and_saves_nothing(client, web_db, saved_reviews):
    for _ in range(2):
        make_example_card(web_db, "multiple_choice")
    web_db.commit()
    first_question = start_quiz(client)
    data = backup_of(client)
    second_question = first_question.tap("Our judgements").tap("Next")
    assert "Card 2 of 2" in second_question.text

    restore(client, data)
    page = second_question.tap("Our judgements")

    assert "Card 1 of 2" in page.text
    assert saved_reviews() == []
