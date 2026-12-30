"""Search the internet for AI-chosen questions about one topic, in a background thread.

A tap on the topic page makes one request, which the provider continues when Claude pauses a long search.
Every search costs money, so nothing here is ever repeated by itself, not after a failure and not after a
restart.

The search is noted in the special source of the topic (see NoteSource.ai_chosen), which the caller has marked
as started (quiz.library.mark_ai_questions_started). The thread is named like those that make cards from
notes, so that a restore is refused while it runs.
"""

import logging
import threading
from collections.abc import Callable

from quiz.cards.checks import AiChosenCard
from quiz.db import session_scope
from quiz.generation.job import (
    THREAD_NAME_PREFIX,
    NotesDeletedError,
    SessionFactory,
    find_source_key,
    get_source,
    mark_failed,
)
from quiz.library import SourceKey, known_questions
from quiz.llm.ai_chosen import Suggestions, suggest_cards
from quiz.llm.base import LLMError, WebSearcher
from quiz.models import Card, NoteSource, SourceStatus
from quiz.notes.texts import simplified_text
from quiz.question_types.kinds import Kind
from quiz.scheduler import new_card_schedule

logger = logging.getLogger(__name__)

QUESTIONS_PER_TAP = 5


def start_ai_questions(
    session_factory: SessionFactory, make_searcher: Callable[[], WebSearcher], source_id: int
) -> threading.Thread:
    """Run one search in a background thread and return that thread."""
    thread = threading.Thread(
        target=run_ai_questions,
        args=(session_factory, make_searcher, source_id),
        name=f"{THREAD_NAME_PREFIX}{source_id}",
        daemon=True,
    )
    thread.start()
    return thread


def run_ai_questions(
    session_factory: SessionFactory, make_searcher: Callable[[], WebSearcher], source_id: int
) -> None:
    """Search once with the topic's title and questions, and save the new cards it gives.

    What goes wrong is shown on the topic page, because in a background thread it would vanish.
    """
    source_key = find_source_key(session_factory, source_id)
    if source_key is None:
        return

    try:
        # No database session is open during the request, which can take minutes.
        with session_scope(session_factory) as db:
            source = get_source(db, source_key)
            topic_title = source.topic.title
            questions_sent = known_questions(db, source.topic_id)
        suggestions = suggest_cards(make_searcher(), topic_title, questions_sent, QUESTIONS_PER_TAP)
        save_ai_questions(session_factory, source_key, suggestions, questions_sent)
    except NotesDeletedError:
        logger.info("The topic of note source %s was deleted during a search for questions", source_id)
    except LLMError as error:
        logger.warning("The search for questions of note source %s failed: %s", source_id, error)
        mark_failed(session_factory, source_key, str(error))
    except Exception as error:
        logger.exception("The search for questions of note source %s crashed", source_id)
        mark_failed(session_factory, source_key, f"Something went wrong: {error}")


def save_ai_questions(
    session_factory: SessionFactory,
    source_key: SourceKey,
    suggestions: Suggestions,
    questions_sent: list[str],
) -> None:
    """Save the suggested cards the topic does not have yet, and end the search, all at once.

    Nothing is left to find when none is new, none was refused, and the topic has no other questions than
    those the search got.
    """
    with session_scope(session_factory) as db:
        source = get_source(db, source_key)
        source.status = SourceStatus.DONE
        source.error = ""
        # Writing first: from here on nobody else can save, so no question is added after they are read.
        db.flush()

        questions_now = known_questions(db, source.topic_id)
        new_cards = _without_known_and_repeated(suggestions.cards, questions_now)
        db.add_all([_make_card(source, suggested_card) for suggested_card in new_cards])
        source.nothing_left = (
            not new_cards and not suggestions.any_refused and questions_now == questions_sent
        )


def _without_known_and_repeated(suggested: list[AiChosenCard], known: list[str]) -> list[AiChosenCard]:
    """Questions count as the same when only case and punctuation differ."""
    seen = {simplified_text(question) for question in known}
    new_cards = []
    for card in suggested:
        question = simplified_text(card.question)
        if question not in seen:
            seen.add(question)
            new_cards.append(card)
    return new_cards


def _make_card(source: NoteSource, suggested: AiChosenCard) -> Card:
    """A new multiple-choice card, due right away like a card from notes."""
    fsrs_state, due = new_card_schedule()
    return Card(
        topic_id=source.topic_id,
        source_id=source.id,
        kind=Kind.MULTIPLE_CHOICE,
        question=suggested.question,
        answer=suggested.answer,
        choices=suggested.choices,
        source_quote="",
        ai_chosen=True,
        explanation=suggested.explanation,
        web_url=suggested.web_url,
        web_title=suggested.web_title,
        fsrs_state=fsrs_state,
        due=due,
    )
