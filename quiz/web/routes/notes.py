"""The notes of a topic: add, delete and regenerate them, and the panel that says how far their cards are.

While cards are being made, a panel on the topic page asks for its own updates (making_progress). The add
notes form is never part of an update, so what the user is typing there stays. Cards can also be made, or
fail, before the page has loaded, so adding and regenerating send the id of the notes along: `?added=12`.
"""

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from quiz.library import (
    PASTED_NOTES_NAME,
    UNFINISHED_STATUSES,
    add_note_source,
    delete_note_source,
    notes_in_progress,
    reset_source_for_regeneration,
)
from quiz.models import NoteSource, Topic
from quiz.notes.importers import NoteImportError, extract_text
from quiz.web.ai_questions_panel import ai_questions_panel
from quiz.web.helpers import (
    CARDS_CHANGED,
    app_settings,
    fingerprint,
    get_or_404,
    htmx_redirect,
    open_db,
    start_card_generation,
    templates,
    unchanged,
)
from quiz.web.making_panel import making_context
from quiz.web.timeline_panel import timeline_panel

router = APIRouter()


@router.post("/topics/{topic_id}/notes")
def add_notes(
    request: Request,
    topic_id: int,
    pasted_text: Annotated[str, Form()] = "",
    notes_file: Annotated[UploadFile | None, File()] = None,
) -> Response:
    """Store pasted or uploaded notes and start generating cards from them in the background.

    The answer loads the topic page, or is the form alone with what is wrong. Both have status 200, as HTMX
    only swaps in a successful response.

    A plain (not async) function on purpose: FastAPI runs it in a worker thread, so reading a
    large file does not hold up other requests.
    """
    filename = ""
    file_data = b""
    if notes_file is not None and notes_file.filename:
        filename = notes_file.filename
        file_data = notes_file.file.read()

    with open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        try:
            name, text = notes_from_form(pasted_text, filename, file_data)
        except NoteImportError as error:
            context = {"topic": topic, "notes_error": str(error), "pasted_text": pasted_text}
            return templates.TemplateResponse(request, "partials/add_notes_form.html", context)
        source = add_note_source(db, topic, name, text)
        source_id = source.id

    # The source must be committed before the generation job, which uses its own database session, reads it.
    start_card_generation(request, source_id)
    return htmx_redirect(added_notes_url(topic_id, source_id))


@router.get("/topics/{topic_id}/progress")
def making_progress(
    request: Request,
    topic_id: int,
    making_ids: Annotated[list[int] | None, Query()] = None,
    finished_ids: Annotated[list[int] | None, Query()] = None,
    shown: str = "",
) -> Response:
    """Polled by the topic page every 2 seconds while cards are being made.

    The address says what the page shows now: the notes `making_ids` in progress, the notes `finished_ids`
    that are done, and the fingerprint `shown`. When notes are done or gone, the panels about the timeline and
    AI-chosen questions are sent too, and the page asks for its lists again.
    """
    with open_db(request) as db:
        topic = db.get(Topic, topic_id)
        if topic is None:
            return htmx_redirect("/topics")
        in_progress = notes_in_progress(db, topic)
        if in_progress and fingerprint(in_progress) == shown:
            return unchanged()

        ids_before = set(making_ids or [])
        ids_now = {notes.source_id for notes in in_progress}
        ids_done = (ids_before | set(finished_ids or [])) - ids_now
        lists_changed = ids_now != ids_before
        context = {"topic": topic, "lists_changed": lists_changed}
        if lists_changed:
            context |= {
                "timeline": timeline_panel(app_settings(request), db, topic),
                "ai_panel": ai_questions_panel(app_settings(request), db, topic),
                "is_oob": True,
            }
        context |= making_context(db, topic, in_progress, ids_done)
        headers = CARDS_CHANGED if lists_changed else None
        return templates.TemplateResponse(
            request, "partials/topic_progress_update.html", context, headers=headers
        )


@router.post("/sources/{source_id}/delete")
def delete_source(request: Request, source_id: int) -> Response:
    with open_db(request) as db:
        source = get_notes_or_404(db, source_id)
        topic_url = f"/topics/{source.topic_id}"
        delete_note_source(db, source)
    return htmx_redirect(topic_url)


@router.post("/sources/{source_id}/regenerate")
def regenerate_source(request: Request, source_id: int) -> Response:
    """Throw away the source's cards and generate new ones. Of two taps at once only the first one starts."""
    # The lock is let go after the database has saved that cards are to be made from the notes.
    with request.app.state.start_lock, open_db(request) as db:
        source = get_notes_or_404(db, source_id)
        url = added_notes_url(source.topic_id, source.id)
        is_already_generating = source.status in UNFINISHED_STATUSES
        if not is_already_generating:
            reset_source_for_regeneration(db, source)

    if not is_already_generating:
        start_card_generation(request, source_id)
    return htmx_redirect(url)


# --- Helpers ---------------------------------------------------------------------------------------------


def get_notes_or_404(db: Session, source_id: int) -> NoteSource:
    """The special source of the AI-chosen cards is not notes, so it can't be deleted or regenerated."""
    source = get_or_404(db, NoteSource, source_id)
    if source.ai_chosen:
        raise HTTPException(status_code=404, detail="Not found")
    return source


def notes_from_form(pasted_text: str, filename: str, file_data: bytes) -> tuple[str, str]:
    """Return (name, text) of the submitted notes. An uploaded file wins over pasted text.

    Raises NoteImportError with a message for the user when there is nothing usable.
    """
    if filename:
        return filename, extract_text(filename, file_data)
    if pasted_text.strip():
        return PASTED_NOTES_NAME, pasted_text.strip()
    raise NoteImportError("Paste some notes or choose a file to upload.")


def added_notes_url(topic_id: int, source_id: int) -> str:
    """The topic page, with a panel about these notes."""
    return f"/topics/{topic_id}?added={source_id}"
