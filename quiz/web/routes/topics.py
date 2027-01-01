"""Topics and their notes: add, edit and delete topics; add, delete and regenerate notes; the buttons for
the timeline and for AI-chosen questions; and the search in the sections of cards of a topic.

While cards are being made, a panel on the topic page asks for its own updates (making_progress). The add
notes form is never part of an update, so what the user is typing there stays. Cards can also be made, or
fail, before the page has loaded, so adding and regenerating send the id of the notes along: `?added=12`.

While the internet is searched for AI-chosen questions, their panel asks for its own updates too
(ai_questions_progress). Its address has how many such cards there were, to tell how many are new. And while
notes are read for the timeline, its missing years are looked up and its questions are made, its panel does
the same (timeline_progress).

No update brings the lists of cards: it says that the cards changed (CARDS_CHANGED), and the search field
of each section of cards asks for its list (card_list).
"""

from dataclasses import dataclass, replace
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from quiz.library import (
    PASTED_NOTES_NAME,
    UNFINISHED_STATUSES,
    NotesInProgress,
    active_card_counts_by_source,
    add_note_source,
    create_topic,
    delete_note_source,
    delete_topic,
    has_active_timeline_cards,
    left_out_cards_of_topic,
    left_out_counts_by_source,
    list_topics,
    mark_ai_questions_started,
    mark_timeline_reading_started,
    notes_in_progress,
    reset_source_for_regeneration,
    update_topic,
)
from quiz.models import NoteSource, Topic
from quiz.notes.importers import NoteImportError, extract_text
from quiz.web.ai_questions import ai_questions_panel
from quiz.web.card_sections import CARD_SECTIONS, show_page_sections, show_section
from quiz.web.helpers import (
    CARDS_CHANGED,
    app_settings,
    fingerprint,
    get_or_404,
    htmx_redirect,
    is_htmx_request,
    open_db,
    quiz_button_context,
    start_ai_questions,
    start_card_generation,
    start_timeline,
    templates,
    unchanged,
)
from quiz.web.timeline_panel import timeline_panel

router = APIRouter()

MISSING_TITLE_MESSAGE = "A topic needs a title."


@dataclass
class FinishedNotes:
    """Notes that cards are no longer being made from, for the panel to say what came of them."""

    source: NoteSource
    card_count: int
    left_out_count: int

    @property
    def made_count(self) -> int:
        """All cards that were made and not removed, also those that are not in the quiz."""
        return self.card_count + self.left_out_count


@router.get("/topics")
def topics_page(request: Request) -> Response:
    with open_db(request) as db:
        return render_topics_page(request, db)


@router.post("/topics")
def add_topic(
    request: Request,
    title: Annotated[str, Form()] = "",
    author: Annotated[str, Form()] = "",
    categories: Annotated[list[str] | None, Form()] = None,
) -> Response:
    """`categories` are the ticked ones. A browser leaves out what is not ticked."""
    chosen_categories = categories or []
    with open_db(request) as db:
        if not title.strip():
            return render_topics_page(
                request, db, chosen_categories, error=MISSING_TITLE_MESSAGE, status_code=400
            )
        topic = create_topic(db, title, author, chosen_categories)
        topic_url = f"/topics/{topic.id}"
    return RedirectResponse(topic_url, status_code=303)


@router.get("/topics/{topic_id}")
def topic_page(request: Request, topic_id: int, added: str = "") -> Response:
    """`added` is the id of notes that were just added or regenerated. It is text, so that a wrong one is
    ignored instead of refused.
    """
    with open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        return render_topic_page(request, db, topic, added=added)


@router.get("/topics/{topic_id}/cards/{section_name}")
def card_list(request: Request, topic_id: int, section_name: str, search: str = "") -> Response:
    """What the search field of a section of cards asks for, while typing and after the cards changed."""
    section = CARD_SECTIONS.get(section_name)
    if section is None:
        raise HTTPException(status_code=404, detail="Not found")

    with open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        shown = show_section(db, topic.id, section, search)
        context = {"is_update": True, "shown": shown, **note_lists_context(db, topic)}
        return templates.TemplateResponse(request, "partials/card_lists_update.html", context)


@router.get("/topics/{topic_id}/edit")
def edit_topic_form(request: Request, topic_id: int) -> Response:
    with open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        return render_topic_edit_form(request, topic, topic.title, topic.author, topic.categories)


@router.post("/topics/{topic_id}")
def save_topic(
    request: Request,
    topic_id: int,
    title: Annotated[str, Form()] = "",
    author: Annotated[str, Form()] = "",
    categories: Annotated[list[str] | None, Form()] = None,
) -> Response:
    chosen_categories = categories or []
    with open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        if not title.strip():
            return render_topic_edit_form(
                request, topic, title, author, chosen_categories, error=MISSING_TITLE_MESSAGE
            )
        update_topic(db, topic, title, author, chosen_categories)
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
            return render_notes_error(request, db, topic, str(error), pasted_text)
        source = add_note_source(db, topic, name, text)
        source_id = source.id

    # The source must be committed before the generation job, which uses its own database session, reads it.
    start_card_generation(request, source_id)
    url = added_notes_url(topic_id, source_id)
    if is_htmx_request(request):
        return htmx_redirect(url)
    return RedirectResponse(url, status_code=303)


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
        context = {
            "topic": topic,
            "lists_changed": lists_changed,
            "timeline": timeline_panel(app_settings(request), db, topic),
            "ai_panel": ai_questions_panel(app_settings(request), db, topic),
            "panel_is_oob": True,
            **panel_context(db, topic, in_progress, ids_done),
        }
        headers = CARDS_CHANGED if lists_changed else None
        return templates.TemplateResponse(
            request, "partials/topic_progress_update.html", context, headers=headers
        )


@router.post("/topics/{topic_id}/timeline")
def read_notes_for_timeline(request: Request, topic_id: int) -> Response:
    """A tap on "Make timeline questions". Reading and searching can cost money, so of two taps at once only
    the first one starts the job. Without notes to read or years to look up, the job only makes the missing
    questions, which asks no model. The answer is the panel.
    """
    settings = app_settings(request)
    starts = False
    # Held until the job has its thread, which is what tells another tap that it runs.
    with request.app.state.start_lock:
        with open_db(request) as db:
            topic = get_or_404(db, Topic, topic_id)
            panel = timeline_panel(settings, db, topic)
            if panel is None:
                return htmx_redirect(f"/topics/{topic_id}")
            # Again, because the page the button is on can be old.
            if panel.can_start:
                mark_timeline_reading_started(db, topic)
                starts = True
                # Read before the job runs, so the page waits for it, also when it is over at once.
                panel = replace(timeline_panel(settings, db, topic), is_busy=True)
        # After the commit, so that the job sees what is marked.
        if starts:
            start_timeline(request, topic_id)

    context = {"topic": topic, "timeline": panel, "panel_is_oob": False}
    return templates.TemplateResponse(request, "partials/timeline_update.html", context)


@router.get("/topics/{topic_id}/timeline/progress")
def timeline_progress(request: Request, topic_id: int, cards_before: int = 0) -> Response:
    """Polled by the panel every 2 seconds while notes are read, years are looked up and questions are made.
    When that is over, it gets the new panel, and the page asks for its lists again.
    """
    with open_db(request) as db:
        topic = db.get(Topic, topic_id)
        if topic is None:
            return htmx_redirect("/topics")
        panel = timeline_panel(app_settings(request), db, topic, cards_before)
        if panel is None:
            return htmx_redirect(f"/topics/{topic_id}")
        if panel.is_busy:
            return unchanged()
        context = {"topic": topic, "timeline": panel, "panel_is_oob": False}
        return templates.TemplateResponse(
            request, "partials/timeline_update.html", context, headers=CARDS_CHANGED
        )


@router.post("/topics/{topic_id}/ai-questions")
def ask_for_ai_questions(request: Request, topic_id: int) -> Response:
    """A tap on "Generate 5 questions". Every search costs money, so it starts only when the button works, and
    of two taps at once only the first one starts. The answer is the panel.
    """
    settings = app_settings(request)
    source_id = None
    # The lock is let go after the database has saved that a search runs.
    with request.app.state.start_lock, open_db(request) as db:
        topic = get_or_404(db, Topic, topic_id)
        panel = ai_questions_panel(settings, db, topic)
        # Again, because the page the button is on can be old.
        if not panel.is_searching and not panel.why_grey:
            source_id = mark_ai_questions_started(db, topic).id
            # Read before the search runs, so the page waits for it, also when it is over at once.
            panel = ai_questions_panel(settings, db, topic)

    if source_id is not None:
        start_ai_questions(request, source_id)
    context = {"topic": topic, "ai_panel": panel, "panel_is_oob": False}
    return templates.TemplateResponse(request, "partials/ai_questions.html", context)


@router.get("/topics/{topic_id}/ai-questions/progress")
def ai_questions_progress(request: Request, topic_id: int, cards_before: int = 0) -> Response:
    """Polled by the panel every 2 seconds while the internet is searched. When that is over, it gets the new
    panel, and the page asks for its lists again.
    """
    with open_db(request) as db:
        topic = db.get(Topic, topic_id)
        if topic is None:
            return htmx_redirect("/topics")
        panel = ai_questions_panel(app_settings(request), db, topic, cards_before)
        if panel.is_searching:
            return unchanged()
        context = {"topic": topic, "ai_panel": panel, "panel_is_oob": False}
        return templates.TemplateResponse(
            request, "partials/ai_questions.html", context, headers=CARDS_CHANGED
        )


@router.get("/reload-page")
def reload_page() -> Response:
    """Makes HTMX load the page again. See the end of topic.html."""
    return Response(headers={"HX-Refresh": "true"})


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


def render_notes_error(request: Request, db: Session, topic: Topic, error: str, pasted_text: str) -> Response:
    """HTMX only swaps in a successful response, so it gets the form alone, with status 200."""
    if is_htmx_request(request):
        context = {"topic": topic, "notes_error": error, "pasted_text": pasted_text}
        return templates.TemplateResponse(request, "partials/add_notes_form.html", context)
    return render_topic_page(request, db, topic, notes_error=error, pasted_text=pasted_text, status_code=400)


def added_notes_url(topic_id: int, source_id: int) -> str:
    """The topic page, with a panel about these notes."""
    return f"/topics/{topic_id}?added={source_id}"


def progress_url(topic_id: int, in_progress: list[NotesInProgress], finished_ids: set[int]) -> str:
    """Where the panel asks for its next update. See making_progress()."""
    query = {
        "making_ids": [notes.source_id for notes in in_progress],
        "finished_ids": sorted(finished_ids),
        "shown": fingerprint(in_progress),
    }
    return f"/topics/{topic_id}/progress?{urlencode(query, doseq=True)}"


def panel_context(
    db: Session, topic: Topic, in_progress: list[NotesInProgress], finished_ids: set[int]
) -> dict:
    """What the panel on top of the topic page needs: the notes in progress, and what came of those done."""
    finished = finished_notes(db, topic, finished_ids)
    return {
        "in_progress": in_progress,
        "finished_notes": finished,
        "new_card_count": sum(notes.card_count for notes in finished),
        "left_out_count": sum(notes.left_out_count for notes in finished),
        "progress_url": progress_url(topic.id, in_progress, finished_ids),
        **quiz_button_context(db),
    }


def finished_notes(db: Session, topic: Topic, finished_ids: set[int]) -> list[FinishedNotes]:
    """Those of the topic's notes that are in `finished_ids`, oldest first. Deleted ones are left out."""
    card_counts = active_card_counts_by_source(db, topic.id)
    left_out_counts = left_out_counts_by_source(db, topic.id)
    return [
        FinishedNotes(
            source=source,
            card_count=card_counts.get(source.id, 0),
            left_out_count=left_out_counts.get(source.id, 0),
        )
        for source in topic.notes
        if source.id in finished_ids
    ]


def note_lists_context(db: Session, topic: Topic) -> dict:
    """What the list of notes and "Left out" need."""
    return {
        "sources": topic.notes,
        "card_counts": active_card_counts_by_source(db, topic.id),
        "left_out_counts": left_out_counts_by_source(db, topic.id),
        "left_out_cards": left_out_cards_of_topic(db, topic.id),
        "has_timeline_questions": has_active_timeline_cards(db, topic.id),
    }


def render_topics_page(
    request: Request,
    db: Session,
    chosen_categories: list[str] | None = None,
    error: str = "",
    status_code: int = 200,
) -> Response:
    context = {"topics": list_topics(db), "chosen_categories": chosen_categories or [], "error": error}
    return templates.TemplateResponse(request, "topics.html", context, status_code=status_code)


def render_topic_edit_form(
    request: Request, topic: Topic, title: str, author: str, chosen_categories: list[str], error: str = ""
) -> Response:
    context = {
        "topic": topic,
        "title": title,
        "author": author,
        "chosen_categories": chosen_categories,
        "error": error,
    }
    return templates.TemplateResponse(request, "partials/topic_edit_form.html", context)


def render_topic_page(
    request: Request,
    db: Session,
    topic: Topic,
    notes_error: str = "",
    pasted_text: str = "",
    status_code: int = 200,
    added: str = "",
) -> Response:
    in_progress = notes_in_progress(db, topic)
    ids_now = {notes.source_id for notes in in_progress}
    # Compared as text, so anything that is not the id of notes of this topic matches nothing.
    added_and_done = {
        source.id for source in topic.notes if str(source.id) == added and source.id not in ids_now
    }
    context = {
        "topic": topic,
        "notes_error": notes_error,
        "pasted_text": pasted_text,
        "is_update": False,
        "timeline": timeline_panel(app_settings(request), db, topic),
        "ai_panel": ai_questions_panel(app_settings(request), db, topic),
        "panel_is_oob": False,
        "card_sections": show_page_sections(db, topic),
        **panel_context(db, topic, in_progress, added_and_done),
        **note_lists_context(db, topic),
    }
    return templates.TemplateResponse(request, "topic.html", context, status_code=status_code)
