"""The history: the days with answers, and the answers of one day. Both pages only show."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import Response

from quiz.history import answers_on, history_page
from quiz.web.helpers import current_quiz_day, day_in_words, open_db, templates
from quiz.web.quiz_pages import RATING_LABELS, answer_context

router = APIRouter()

# Far wider than any real answer. Without limits a made-up address such as /history/9999-12-31 would crash,
# because there are no days after it to count with.
FIRST_DAY = date(1900, 1, 1)
LAST_DAY = date(2999, 12, 31)


@router.get("/history")
def history_page_route(
    request: Request, until: Annotated[date | None, Query(ge=FIRST_DAY, le=LAST_DAY)] = None
) -> Response:
    """The newest days with answers, or with `until` the ones up to that day."""
    today = current_quiz_day()
    with open_db(request) as db:
        page = history_page(db, until or today)
        days = [(day_in_words(history_day.day, today), history_day) for history_day in page.days]
        context = {"days": days, "older_until": page.older_until, "until": until}
        return templates.TemplateResponse(request, "history.html", context)


@router.get("/history/{day}")
def history_day_page(request: Request, day: Annotated[date, Path(ge=FIRST_DAY, le=LAST_DAY)]) -> Response:
    with open_db(request) as db:
        answers = [{"review": review, **answer_context(review.card)} for review in answers_on(db, day)]
        context = {
            "title": day_in_words(day, current_quiz_day()),
            "answers": answers,
            "rating_labels": RATING_LABELS,
        }
        return templates.TemplateResponse(request, "history_day.html", context)
