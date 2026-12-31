"""Read the unread notes of one topic for its timeline, and make its timeline questions, in a background
thread.

Only a tap on the topic page starts this, never the making of cards. The tap has marked the notes as being
read (quiz.library.mark_timeline_reading_started). They are read one after another and each is saved at once,
so a later failure loses nothing. Then the questions are made from what is on the timeline, without a model.
The thread is started like those that make cards from notes, so that a restore is refused while it runs.
"""

import logging
import threading

from quiz.categories import has_timeline
from quiz.db import session_scope
from quiz.generation.job import (
    NotesDeletedError,
    ProviderFactory,
    SessionFactory,
    add_timeline_cards,
    card_maker_problem,
    get_source,
    start_thread,
    thread_is_running,
)
from quiz.library import SourceKey, timeline_entries_of_topic
from quiz.llm.base import LLMError, LLMProvider
from quiz.llm.timeline import read_timeline
from quiz.models import TimelineStatus, Topic

logger = logging.getLogger(__name__)


def start_timeline(
    session_factory: SessionFactory, make_card_maker: ProviderFactory, topic_id: int
) -> threading.Thread:
    """Run run_timeline() in a background thread and return that thread."""
    args = (session_factory, make_card_maker, topic_id)
    return start_thread(run_timeline, args, key=_thread_key(topic_id))


def is_running(topic_id: int) -> bool:
    """Whether the thread of start_timeline() still works on this topic. All its notes can be read by then,
    with the questions still to be saved.
    """
    return thread_is_running(_thread_key(topic_id))


def _thread_key(topic_id: int) -> str:
    return f"timeline-{topic_id}"


def run_timeline(session_factory: SessionFactory, make_card_maker: ProviderFactory, topic_id: int) -> None:
    """Read the marked notes of the topic, and make the questions that are new, also from a part of them."""
    read_marked_notes(session_factory, make_card_maker, topic_id)
    add_timeline_cards(session_factory, topic_id)


def read_marked_notes(
    session_factory: SessionFactory, make_card_maker: ProviderFactory, topic_id: int
) -> None:
    """Read the notes of the topic that are marked as being read, until a request fails.

    What goes wrong is shown on the topic page, because in a background thread it would vanish.
    """
    try:
        card_maker = make_card_maker()
        while source_key := next_notes(session_factory, topic_id):
            try:
                read_into_timeline(session_factory, card_maker, source_key)
            except NotesDeletedError:
                logger.info("Note source %s was deleted, so it is not read", source_key.id)
        # Some are still marked when the topic was unmarked while its notes were read.
        mark_unread(session_factory, topic_id, "")
    except LLMError as error:
        logger.warning("Reading notes of topic %s for its timeline failed: %s", topic_id, error)
        mark_unread(session_factory, topic_id, card_maker_problem(error))
    except Exception as error:
        logger.exception("Reading notes of topic %s for its timeline crashed", topic_id)
        mark_unread(session_factory, topic_id, f"Something went wrong: {error}")


def read_into_timeline(
    session_factory: SessionFactory, card_maker: LLMProvider, source_key: SourceKey
) -> None:
    """Ask the card maker what these notes hold for the timeline, and save that in place of what they held."""
    with session_scope(session_factory) as db:
        source = get_source(db, source_key)
        topic_title, text = source.topic.title, source.text
        known_groups = [entry.group_name for entry in timeline_entries_of_topic(source.topic)]

    # No database session is open during the requests, which can take minutes.
    entries = read_timeline(card_maker, topic_title, text, known_groups)

    with session_scope(session_factory) as db:
        source = get_source(db, source_key)
        source.timeline_entries = entries
        source.timeline_status = TimelineStatus.READ


def next_notes(session_factory: SessionFactory, topic_id: int) -> SourceKey | None:
    """The oldest notes of the topic that are still marked as being read. None also when the topic is gone or
    has no timeline any more, so that nothing more is read.
    """
    with session_scope(session_factory) as db:
        topic = db.get(Topic, topic_id)
        if topic is None or not has_timeline(topic):
            return None
        return next(
            (
                SourceKey(notes.id, notes.created_at)
                for notes in topic.notes
                if notes.timeline_status == TimelineStatus.READING
            ),
            None,
        )


def mark_unread(session_factory: SessionFactory, topic_id: int, error: str) -> None:
    """For the topic's notes that the reading did not get to, with why when something went wrong."""
    with session_scope(session_factory) as db:
        topic = db.get(Topic, topic_id)
        if topic is None:
            return
        for notes in topic.notes:
            if notes.timeline_status == TimelineStatus.READING:
                notes.timeline_status = TimelineStatus.UNREAD
                notes.timeline_error = error
