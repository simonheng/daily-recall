"""Downloading everything as one file."""

import sqlite3
import tempfile
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from starlette.background import BackgroundTask

from quiz.backup import backup_file_name
from quiz.copies import copy_database

router = APIRouter()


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
