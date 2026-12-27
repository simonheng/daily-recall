"""Topics and their notes: add, edit and delete topics; add, delete and regenerate notes."""

from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from quiz.library import (
    PASTED_NOTES_NAME,
    active_card_counts_by_source,
    active_cards_of_topic,
    add_note_source,
    create_topic,
    delete_note_source,
    delete_topic,
    list_topics,
    reset_source_for_regeneration,
    update_topic,
)
from quiz.models import NoteSource, SourceStatus, Topic
from quiz.notes.importers import NoteImportError, extract_text
from quiz.web.helpers import get_or_404, htmx_redirect, open_db, start_card_generation, templates

router = APIRouter()

UNFINISHED_STATUSES = {SourceStatus.PENDING, SourceStatus.GENERATING}
MISSING_TITLE_MESSAGE = "A topic needs a title."


@router.get("/topics")
def topics_page(request: Request) -> Response:
    with open_db(request) as db:
        return render_topics_page(request, db)


@router.post("/topics")
def add_topic(
    request: Request, title: Annotated[str, Form()] = "", author: Annotated[str, Form()] = ""
) -> Response:
    with open_db(request) as db:
        if not title.strip():
            return render_topics_page(request, db, error=MISSING_TITLE_MESSAGE, status_code=400)
        topic = create_topic(db, title, author)
        topic_url = f"/topics/{topic.id}"
    return RedirectResponse(topic_url, status_code=303)


@router.get("/topics/{topic_id}")
def topic_page(request: Request, topic_id: int) -> Response:
    with open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        return render_topic_page(request, db, topic)


@router.get("/topics/{topic_id}/edit")
def edit_topic_form(request: Request, topic_id: int) -> Response:
    with open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        return render_topic_edit_form(request, topic, topic.title, topic.author)


@router.post("/topics/{topic_id}")
def save_topic(
    request: Request,
    topic_id: int,
    title: Annotated[str, Form()] = "",
    author: Annotated[str, Form()] = "",
) -> Response:
    with open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        if not title.strip():
            return render_topic_edit_form(request, topic, title, author, error=MISSING_TITLE_MESSAGE)
        update_topic(db, topic, title, author)
    return htmx_redirect(f"/topics/{topic_id}")


@router.post("/topics/{topic_id}/delete")
def delete_topic_with_notes(request: Request, topic_id: int) -> Response:
    with open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        delete_topic(db, topic)
    return htmx_redirect("/topics")


@router.post("/topics/{topic_id}/notes")
def add_notes(
    request: Request,
    topic_id: int,
    pasted_text: Annotated[str, Form()] = "",
    notes_file: Annotated[UploadFile | None, File()] = None,
) -> Response:
    """Store pasted or uploaded notes and start generating cards from them in the background.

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
            return render_topic_page(
                request, db, topic, notes_error=str(error), pasted_text=pasted_text, status_code=400
            )
        source = add_note_source(db, topic, name, text)
        source_id = source.id

    # The source must be committed before the generation job, which uses its own database session, reads it.
    start_card_generation(request, source_id)
    return RedirectResponse(f"/topics/{topic_id}", status_code=303)


@router.get("/sources/{source_id}/status")
def source_status(request: Request, source_id: int) -> Response:
    """Polled by the topic page every 2 seconds while cards are being generated."""
    with open_db(request) as db:
        source = db.get(NoteSource, source_id)
        if source is None:
            return Response("")
        card_counts = active_card_counts_by_source(db, source.topic_id)
        context = {"source": source, "card_count": card_counts.get(source.id, 0)}
        response = templates.TemplateResponse(request, "partials/source_status.html", context)

    generation_has_ended = source.status not in UNFINISHED_STATUSES
    if generation_has_ended:
        # Reload the whole page so the new cards appear in the card list.
        response.headers["HX-Refresh"] = "true"
    return response


@router.post("/sources/{source_id}/delete")
def delete_source(request: Request, source_id: int) -> Response:
    with open_db(request) as db:
        source = get_or_404(db, NoteSource, source_id)
        topic_url = f"/topics/{source.topic_id}"
        delete_note_source(db, source)
    return htmx_redirect(topic_url)


@router.post("/sources/{source_id}/regenerate")
def regenerate_source(request: Request, source_id: int) -> Response:
    """Throw away the source's cards and generate new ones."""
    with open_db(request) as db:
        source = get_or_404(db, NoteSource, source_id)
        topic_url = f"/topics/{source.topic_id}"
        is_already_generating = source.status in UNFINISHED_STATUSES
        if not is_already_generating:
            reset_source_for_regeneration(db, source)

    if not is_already_generating:
        start_card_generation(request, source_id)
    return htmx_redirect(topic_url)


# --- Helpers ---------------------------------------------------------------------------------------------


def notes_from_form(pasted_text: str, filename: str, file_data: bytes) -> tuple[str, str]:
    """Return (name, text) of the submitted notes. An uploaded file wins over pasted text.

    Raises NoteImportError with a message for the user when there is nothing usable.
    """
    if filename:
        return filename, extract_text(filename, file_data)
    if pasted_text.strip():
        return PASTED_NOTES_NAME, pasted_text.strip()
    raise NoteImportError("Paste some notes or choose a file to upload.")


def render_topics_page(request: Request, db: Session, error: str = "", status_code: int = 200) -> Response:
    context = {"topics": list_topics(db), "error": error}
    return templates.TemplateResponse(request, "topics.html", context, status_code=status_code)


def render_topic_edit_form(
    request: Request, topic: Topic, title: str, author: str, error: str = ""
) -> Response:
    context = {"topic": topic, "title": title, "author": author, "error": error}
    return templates.TemplateResponse(request, "partials/topic_edit_form.html", context)


def render_topic_page(
    request: Request,
    db: Session,
    topic: Topic,
    notes_error: str = "",
    pasted_text: str = "",
    status_code: int = 200,
) -> Response:
    context = {
        "topic": topic,
        "sources": sorted(topic.sources, key=lambda source: source.id),
        "card_counts": active_card_counts_by_source(db, topic.id),
        "cards": active_cards_of_topic(db, topic.id),
        "notes_error": notes_error,
        "pasted_text": pasted_text,
    }
    return templates.TemplateResponse(request, "topic.html", context, status_code=status_code)
