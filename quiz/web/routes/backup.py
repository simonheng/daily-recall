"""Downloading everything as one file, and restoring such a file or a copy the app made.

Restoring takes two steps: the file is checked and waits, and a page asks whether it may replace everything.
"""

import sqlite3
import tempfile
from datetime import date
from pathlib import Path
from typing import Annotated, BinaryIO

from fastapi import APIRouter, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from starlette.background import BackgroundTask

from quiz.backup import (
    BackupError,
    CheckedBackup,
    DataSummary,
    backup_file_name,
    check_backup,
    restore_backup,
    summarize,
)
from quiz.copies import copy_database, saved_copies
from quiz.quiz_days import quiz_day_of
from quiz.web.helpers import current_quiz_day, day_in_words, open_db, templates

router = APIRouter()

NO_FILE_MESSAGE = "Choose a backup file first."
NO_COPY_MESSAGE = "That copy is not there any more."
NOT_WAITING_MESSAGE = "This backup is no longer waiting here. Choose it again."


@router.get("/settings/backup")
def download_backup(request: Request) -> Response:
    """Send a whole copy, never the database file itself: that can change while it is sent."""
    folder = tempfile.TemporaryDirectory()
    backup_file = Path(folder.name) / backup_file_name(date.today())
    try:
        copy_database(request.app.state.database_file, backup_file)
    except (OSError, sqlite3.Error) as error:
        folder.cleanup()
        return PlainTextResponse(f"The backup could not be made: {error}.", status_code=500)
    return FileResponse(
        backup_file,
        media_type="application/vnd.sqlite3",
        filename=backup_file.name,
        background=BackgroundTask(folder.cleanup),
    )


@router.post("/settings/restore")
def check_uploaded_backup(
    request: Request, backup_file: Annotated[UploadFile | None, File()] = None
) -> Response:
    if backup_file is None or not backup_file.filename:
        return show_refusal(request, NO_FILE_MESSAGE)
    return ask_to_replace(request, backup_file.file)


@router.post("/settings/restore-copy")
def check_saved_copy(request: Request, copy_name: Annotated[str, Form()] = "") -> Response:
    """The name is looked up among the app's own copies, and never used as a path."""
    copies = saved_copies(request.app.state.database_file)
    saved_copy = next((copy for copy in copies if copy.file.name == copy_name), None)
    if saved_copy is None:
        return show_refusal(request, NO_COPY_MESSAGE)
    with saved_copy.file.open("rb") as copy_file:
        return ask_to_replace(request, copy_file, called="copy")


@router.post("/settings/restore/confirm")
def confirm_restore(request: Request, token: Annotated[str, Form()] = "") -> Response:
    # A second tap waits here, and then finds the backup restored already. So does an old confirmation page.
    with request.app.state.restore_lock:
        checked = request.app.state.checked_backup
        if checked is None or token != checked.token:
            return show_refusal(request, NOT_WAITING_MESSAGE)
        if checked.is_restored:
            return RedirectResponse("/settings?restored=again", status_code=303)
        try:
            restore_backup(checked, request.app.state.database_file)
        except BackupError as error:
            return show_refusal(request, str(error))
        checked.is_restored = True
        # The token and the flag are all that a second tap needs.
        checked.folder.cleanup()
    return RedirectResponse("/settings?restored=true", status_code=303)


def ask_to_replace(request: Request, backup: BinaryIO, called: str = "backup") -> Response:
    """Check the backup, and show what is in it next to what is in the app. `called` is what the page calls
    it: a copy the app made is a "copy".
    """
    try:
        checked = check_backup(backup)
    except BackupError as error:
        return show_refusal(request, str(error))
    keep_for_confirmation(request.app, checked)

    with open_db(request) as db:
        current = summarize(db)
    sides = [
        (name, summary, last_answer_in_words(summary))
        for name, summary in [("Now in the app", current), (f"In the {called}", checked.summary)]
    ]
    context = {"error": "", "called": called, "sides": sides, "token": checked.token}
    return templates.TemplateResponse(request, "restore.html", context)


def keep_for_confirmation(app: FastAPI, checked: CheckedBackup) -> None:
    """In memory, which is enough as the app is one process. It takes the place of the one before."""
    # Not while that one is being restored.
    with app.state.restore_lock:
        if app.state.checked_backup is not None:
            app.state.checked_backup.folder.cleanup()
        app.state.checked_backup = checked


def last_answer_in_words(summary: DataSummary) -> str:
    if summary.last_answer_at is None:
        return "No answers yet."
    day = day_in_words(quiz_day_of(summary.last_answer_at), current_quiz_day())
    return f"Last answer: {day}."


def show_refusal(request: Request, error: str) -> Response:
    """Why nothing was restored, with the form to try again."""
    return templates.TemplateResponse(request, "restore.html", {"error": error}, status_code=400)
