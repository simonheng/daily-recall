"""The FastAPI application: database setup, static files and routes."""

import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from quiz.config import Settings, get_settings
from quiz.db import database_file_of, init_db, make_engine, make_session_factory
from quiz.generation.background import mark_interrupted_sources_failed
from quiz.llm.base import LLMProvider
from quiz.web.current_question import NotTheCurrentCardError
from quiz.web.helpers import STATIC_DIR
from quiz.web.other_websites import RefuseOtherWebsites
from quiz.web.quiz_pages import show_current_card
from quiz.web.routes import (
    backup,
    cards,
    history,
    notes,
    puzzles,
    quiz,
    settings_page,
    topic_panels,
    topics,
    typed_answers,
)


@asynccontextmanager
async def remove_checked_backup_at_shutdown(app: FastAPI) -> AsyncIterator[None]:
    """A backup that still waits is removed here: after SIGTERM, Python's own clean-up does not run."""
    yield
    if app.state.checked_backup is not None:
        app.state.checked_backup.folder.cleanup()


def create_app(
    settings: Settings | None = None,
    provider: LLMProvider | None = None,
    run_jobs_in_background: bool = True,
    card_maker: LLMProvider | None = None,
) -> FastAPI:
    """Build the app. Tests pass their own settings (a temporary database), a FakeProvider, and
    run_jobs_in_background=False so card generation finishes before the request returns.

    `provider` checks the answers and also makes the cards, unless there is a `card_maker` too.
    """
    settings = settings or get_settings()

    engine = make_engine(settings.database_url)
    init_db(engine)
    session_factory = make_session_factory(engine)
    mark_interrupted_sources_failed(session_factory)

    app = FastAPI(title="Daily Recall", lifespan=remove_checked_backup_at_shutdown)
    # Shared with the routes through request.app.state (see quiz/web/helpers.py).
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.database_file = database_file_of(engine)
    # The backup that is checked and waits for "Replace everything", and what keeps two restores apart.
    app.state.checked_backup = None
    app.state.restore_lock = threading.Lock()
    # So that a double tap, or two devices, start only one search for AI-chosen questions, one reading of
    # notes for a timeline, or one "Regenerate cards". A second job would cost money or make the cards twice.
    app.state.start_lock = threading.Lock()
    app.state.answer_checker = provider
    app.state.card_maker = card_maker or provider
    app.state.run_jobs_in_background = run_jobs_in_background

    app.add_middleware(RefuseOtherWebsites)
    app.add_exception_handler(NotTheCurrentCardError, show_current_card)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(quiz.router)
    app.include_router(puzzles.router)
    app.include_router(typed_answers.router)
    app.include_router(topics.router)
    app.include_router(notes.router)
    app.include_router(topic_panels.router)
    app.include_router(cards.router)
    app.include_router(history.router)
    app.include_router(settings_page.router)
    app.include_router(backup.router)
    return app


app = create_app()
