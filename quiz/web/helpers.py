"""Small helpers the route modules share: templates, database sessions, the LLM provider, background jobs, and
HTMX requests.
"""

import hashlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.templating import Jinja2Templates
from jinja2 import StrictUndefined
from sqlalchemy.orm import Session

from quiz.categories import CATEGORIES, category_labels
from quiz.config import Settings
from quiz.daily_quiz import choose_card_ids, todays_quiz
from quiz.db import session_scope
from quiz.generation import ai_chosen_job, job, timeline_job
from quiz.generation.background import start_thread
from quiz.library import UNFINISHED_STATUSES
from quiz.llm.base import LLMProvider, get_answer_checker, get_card_maker
from quiz.models import ModelRole, SourceStatus
from quiz.preferences import COLOR_SCHEMES, load_color_scheme
from quiz.question_types.placement import NOT_PLACED
from quiz.question_types.registry import KIND_LABELS, load_content
from quiz.quiz_days import quiz_day_of
from quiz.token_counts import token_counter

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"

# The header of an answer that changed the cards of a topic. The search fields on the topic page then ask for
# their lists again, with what is typed in them. They listen on the body, as there is more than one.
CARDS_CHANGED = {"HX-Trigger": '{"cards-changed": {"target": "body"}}'}


def file_version(path: Path) -> str:
    """A short name for what a file holds, to put in its address. After an update the address is then a new
    one: under the old address a browser would go on using its old copy of the file.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def day_in_words(day: date, today: date) -> str:
    """A quiz day as the history names it: "Today", "Yesterday", "Saturday 26 December", with the year when
    that is not this year's.
    """
    days_back = (today - day).days
    if days_back == 0:
        return "Today"
    if days_back == 1:
        return "Yesterday"
    # day.day, because strftime has no day without a leading zero that works everywhere.
    words = f"{day:%A} {day.day} {day:%B}"
    return words if day.year == today.year else f"{words} {day.year}"


def short_date(day: date, today: date) -> str:
    """ "3 Dec", or "3 Dec 2025" for another year than this one."""
    words = f"{day.day} {day:%b}"
    return words if day.year == today.year else f"{words} {day.year}"


def date_in_words(day: date, today: date) -> str:
    """ "30 December", with the year when that is not this year's."""
    words = f"{day.day} {day:%B}"
    return words if day.year == today.year else f"{words} {day.year}"


def date_and_time(moment: datetime, today: date) -> str:
    """ "30 December, 14:12", with the year when that is not this year's."""
    return f"{date_in_words(moment, today)}, {moment:%H:%M}"


def host_name(url: str) -> str:
    """The site a web address leads to, such as "example.com", without "www."."""
    return (urlsplit(url).hostname or "").removeprefix("www.")


def color_scheme_context(request: Request) -> dict:
    """What base.html needs on every page. A function, so that pieces of a page don't read the database."""

    def page_color_scheme() -> str:
        with open_db(request) as db:
            return load_color_scheme(db)

    return {"page_color_scheme": page_color_scheme}


templates = Jinja2Templates(directory=TEMPLATES_DIR, context_processors=[color_scheme_context])
# A misspelled or forgotten name is an error, not an empty spot on the page.
templates.env.undefined = StrictUndefined
# Names the templates compare against, so the values are written only once.
templates.env.globals.update(
    CATEGORIES=CATEGORIES,
    category_labels=category_labels,
    COLOR_SCHEMES=COLOR_SCHEMES,
    KIND_LABELS=KIND_LABELS,
    NOT_PLACED=NOT_PLACED,
    SourceStatus=SourceStatus,
    UNFINISHED_STATUSES=UNFINISHED_STATUSES,
    STYLE_VERSION=file_version(STATIC_DIR / "style.css"),
    host_name=host_name,
    load_content=load_content,
)


@contextmanager
def open_db(request: Request) -> Iterator[Session]:
    """A database session that commits when the block ends without an error."""
    with session_scope(request.app.state.session_factory) as db:
        yield db


def app_settings(request: Request) -> Settings:
    return request.app.state.settings


def card_maker_for(app: FastAPI) -> LLMProvider:
    """The card maker passed to create_app (tests), else the one configured in .env."""
    if app.state.card_maker is not None:
        return app.state.card_maker
    count_tokens = token_counter(app.state.database_file, ModelRole.CARD_MAKER)
    return get_card_maker(app.state.settings, count_tokens)


def answer_checker_for(app: FastAPI) -> LLMProvider:
    """The answer checker passed to create_app (tests), else the one configured in .env."""
    if app.state.answer_checker is not None:
        return app.state.answer_checker
    count_tokens = token_counter(app.state.database_file, ModelRole.ANSWER_CHECKER)
    return get_answer_checker(app.state.settings, count_tokens)


def start_card_generation(request: Request, source_id: int) -> None:
    """Generate cards for a note source. Call it after the source has been committed."""
    app = request.app
    _run_job(
        app,
        job.run_generation,
        partial(card_maker_for, app),
        partial(answer_checker_for, app),
        source_id,
        key=source_id,
    )


def start_ai_questions(request: Request, source_id: int) -> None:
    """Search the internet for questions, for the topic of this special source. Call it after the source has
    been committed. It costs money, so call it once for one tap.
    """
    app = request.app
    # The card maker can search: the button only works when Settings.can_search_the_web() says so.
    make_searcher = partial(card_maker_for, app)
    _run_job(app, ai_chosen_job.run_ai_questions, make_searcher, source_id, key=source_id)


def start_timeline(request: Request, topic_id: int) -> None:
    """Read the topic's unread notes for its timeline and look up the years that are missing. Call it after
    the unread notes have been marked as being read and that has been committed. It can cost money, so call it
    once for one tap.
    """
    app = request.app
    can_search = app.state.settings.can_search_the_web()
    _run_job(
        app,
        timeline_job.run_timeline,
        partial(card_maker_for, app),
        topic_id,
        can_search,
        key=timeline_job.thread_key(topic_id),
    )


def _run_job(app: FastAPI, run: Callable[..., None], *args: object, key: object) -> None:
    """Run a job in a thread of its own, or for tests right away. `key` tells the threads apart."""
    job_args = (app.state.session_factory, *args)
    if app.state.run_jobs_in_background:
        start_thread(run, job_args, key)
    else:
        run(*job_args)


def utc_now() -> datetime:
    return datetime.now(UTC)


def current_quiz_day() -> date:
    """Today for the quiz and the streak: until 4 in the morning it is still the day before."""
    return quiz_day_of(utc_now())


def quiz_button_context(db: Session) -> dict:
    """What partials/quiz_button.html needs.

    `quiz_action` is what the button does: "continue" the quiz in progress, "start" today's first one, "more"
    for an extra round after it, or "" when there is nothing to quiz and so no button. `cards_for_today` is
    how many cards a quiz started now would have.
    """
    quiz = todays_quiz(db, current_quiz_day())
    cards_for_today = len(choose_card_ids(db, utc_now()))
    if quiz is not None and not quiz.is_finished:
        quiz_action = "continue"
    elif cards_for_today == 0:
        quiz_action = ""
    elif quiz is None:
        quiz_action = "start"
    else:
        quiz_action = "more"
    return {"quiz": quiz, "cards_for_today": cards_for_today, "quiz_action": quiz_action}


def get_or_404[Model](db: Session, model: type[Model], row_id: int) -> Model:
    row = db.get(model, row_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Not found")
    return row


def htmx_redirect(url: str) -> Response:
    """Make HTMX load a whole new page instead of swapping in a fragment."""
    return Response(status_code=200, headers={"HX-Redirect": url})


def is_htmx_request(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def fingerprint(*shown: object) -> str:
    """A short name for what a page shows. An update sends it back, to learn whether anything changed."""
    return hashlib.sha256(repr(shown).encode()).hexdigest()[:12]


def unchanged() -> Response:
    """HTMX leaves the page alone, so a screen reader does not read the same text again."""
    return Response(status_code=204)
