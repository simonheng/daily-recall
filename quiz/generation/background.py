"""What every background job needs: to run in a thread, to find its notes again, and to leave a message when
it can't go on.

The names of the threads tell that a job is at work, and a restore is refused meanwhile. So every job that
writes is started with start_thread().
"""

import threading
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from quiz.db import session_scope
from quiz.library import UNFINISHED_STATUSES, SourceKey, find_source
from quiz.llm.base import LLMError, LLMProvider
from quiz.models import NoteSource, SourceStatus, TimelineStatus

SessionFactory = sessionmaker[Session]
# Returns the card maker or the answer checker.
ProviderFactory = Callable[[], LLMProvider]

INTERRUPTED_MESSAGE = "Making cards was interrupted. Press Regenerate cards."
# For a search for AI-chosen questions (quiz/generation/ai_chosen_job.py). The page says before it that no
# questions were added.
AI_QUESTIONS_INTERRUPTED_MESSAGE = "The app was stopped before they were ready."
# For reading notes for a timeline (quiz/generation/timeline_job.py).
TIMELINE_INTERRUPTED_MESSAGE = "The app was stopped while reading them."

# How the threads of the jobs are told apart from others.
THREAD_NAME_PREFIX = "background-job-"


def start_thread(run: Callable[..., None], args: tuple, key: object) -> threading.Thread:
    """Run `run(*args)` in a background thread and return that thread. `key` tells these threads apart. Their
    names tell that they work on notes, see a_job_is_running().
    """
    thread = threading.Thread(target=run, args=args, name=f"{THREAD_NAME_PREFIX}{key}", daemon=True)
    thread.start()
    return thread


def a_job_is_running() -> bool:
    """Whether a thread is making cards now, also for notes that were deleted meanwhile, or searching for
    AI-chosen questions, or reading notes for a timeline.
    """
    return any(thread.name.startswith(THREAD_NAME_PREFIX) for thread in threading.enumerate())


def thread_is_running(key: object) -> bool:
    """Whether the thread that start_thread() started with this key is still at work."""
    name = f"{THREAD_NAME_PREFIX}{key}"
    return any(thread.name == name for thread in threading.enumerate())


class NotesDeletedError(Exception):
    """The user deleted the notes while a job was working on them."""


def find_source_key(session_factory: SessionFactory, source_id: int) -> SourceKey | None:
    with session_scope(session_factory) as db:
        source = db.get(NoteSource, source_id)
        return SourceKey(source.id, source.created_at) if source is not None else None


def get_source(db: Session, source_key: SourceKey) -> NoteSource:
    source = find_source(db, source_key)
    if source is None:
        raise NotesDeletedError
    return source


def card_maker_problem(error: LLMError) -> str:
    """What the topic page says. It names the model to look at, as another one may check the answers."""
    return f"There is a problem with the model that makes the cards. {error}"


def mark_failed(session_factory: SessionFactory, source_key: SourceKey, message: str) -> None:
    with session_scope(session_factory) as db:
        source = find_source(db, source_key)
        if source is not None:
            source.status = SourceStatus.FAILED
            source.error = message


def mark_interrupted_sources_failed(session_factory: SessionFactory) -> None:
    """Called at startup and for a backup: notes still 'generating' in it have no thread any more, and
    neither has a search for AI-chosen questions or notes still being read for a timeline.
    """
    with session_scope(session_factory) as db:
        query = select(NoteSource).where(NoteSource.status.in_(UNFINISHED_STATUSES))
        for source in db.scalars(query):
            source.status = SourceStatus.FAILED
            source.error = AI_QUESTIONS_INTERRUPTED_MESSAGE if source.ai_chosen else INTERRUPTED_MESSAGE

        being_read = select(NoteSource).where(NoteSource.timeline_status == TimelineStatus.READING)
        for source in db.scalars(being_read):
            source.timeline_status = TimelineStatus.UNREAD
            source.timeline_error = TIMELINE_INTERRUPTED_MESSAGE
