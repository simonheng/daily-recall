"""The two panels of the topic page with a button of their own: "Make timeline questions" and "Generate 5
questions".

While the internet is searched for AI-chosen questions, their panel asks for its own updates
(ai_questions_progress). Its address has how many such cards there were, to tell how many are new. And while
notes are read for the timeline, its missing years are looked up and its questions are made, its panel does
the same (timeline_progress).
"""

from dataclasses import replace

from fastapi import APIRouter, Request
from fastapi.responses import Response

from quiz.library import mark_ai_questions_started
from quiz.models import Topic
from quiz.timeline.database import mark_timeline_reading_started
from quiz.web.ai_questions_panel import ai_questions_panel
from quiz.web.helpers import (
    CARDS_CHANGED,
    app_settings,
    get_or_404,
    htmx_redirect,
    open_db,
    start_ai_questions,
    start_timeline,
    templates,
    unchanged,
)
from quiz.web.timeline_panel import timeline_panel

router = APIRouter()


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

    context = {"topic": topic, "timeline": panel, "is_oob": False}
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
        context = {"topic": topic, "timeline": panel, "is_oob": False}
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
        if panel.can_start:
            source_id = mark_ai_questions_started(db, topic).id
            # Read before the search runs, so the page waits for it, also when it is over at once.
            panel = ai_questions_panel(settings, db, topic)

    if source_id is not None:
        start_ai_questions(request, source_id)
    context = {"topic": topic, "ai_panel": panel, "is_oob": False}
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
        if panel.is_busy:
            return unchanged()
        context = {"topic": topic, "ai_panel": panel, "is_oob": False}
        return templates.TemplateResponse(
            request, "partials/ai_questions.html", context, headers=CARDS_CHANGED
        )
