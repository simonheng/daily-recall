"""Topics: the list of them, adding, editing and deleting one, its page, and the search in its sections of
cards.

The updates of the panels (notes.py, topic_panels.py) never bring the lists of cards: they say that the
cards changed (CARDS_CHANGED), and the search field of each section of cards asks for its list (card_list).
"""

from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from quiz.cards.states import left_out_cards_of_topic
from quiz.library import (
    active_card_counts_by_source,
    create_topic,
    delete_topic,
    left_out_counts_by_source,
    list_topics,
    notes_in_progress,
    update_topic,
)
from quiz.models import Topic
from quiz.timeline.database import has_active_timeline_cards
from quiz.web.ai_questions_panel import ai_questions_panel
from quiz.web.card_sections import CARD_SECTIONS, show_page_sections, show_section
from quiz.web.helpers import app_settings, get_or_404, htmx_redirect, open_db, templates
from quiz.web.making_panel import making_context
from quiz.web.timeline_panel import timeline_panel

router = APIRouter()

MISSING_TITLE_MESSAGE = "A topic needs a title."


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
        context = {"is_oob": True, "shown": shown}
        # Only the main section brings the notes and the left-out cards.
        if section.is_main:
            context |= note_lists_context(db, topic)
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


@router.get("/reload-page")
def reload_page() -> Response:
    """Makes HTMX load the page again. See the end of topic.html."""
    return Response(headers={"HX-Refresh": "true"})


# --- Helpers ---------------------------------------------------------------------------------------------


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


def render_topic_page(request: Request, db: Session, topic: Topic, added: str = "") -> Response:
    in_progress = notes_in_progress(db, topic)
    ids_now = {notes.source_id for notes in in_progress}
    # Compared as text, so anything that is not the id of notes of this topic matches nothing.
    added_and_done = {
        source.id for source in topic.notes if str(source.id) == added and source.id not in ids_now
    }
    context = {
        "topic": topic,
        # The form "Add notes" is empty on a page. Only its own answer has something to say in it.
        "notes_error": "",
        "pasted_text": "",
        "is_oob": False,
        "timeline": timeline_panel(app_settings(request), db, topic),
        "ai_panel": ai_questions_panel(app_settings(request), db, topic),
        "card_sections": show_page_sections(db, topic),
        **making_context(db, topic, in_progress, added_and_done),
        **note_lists_context(db, topic),
    }
    return templates.TemplateResponse(request, "topic.html", context)
