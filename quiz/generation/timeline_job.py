"""Read the unread notes of one topic for its timeline, look up the years they don't have, and make its
timeline questions, in a background thread.

Only a tap on the topic page starts this, never the making of cards. The tap has marked the notes as being
read (quiz.timeline.database.mark_timeline_reading_started). They are read one after another and each is saved
at once, so a later failure loses nothing. Then, when the card maker can search and AI-chosen questions are
on, one search of the internet asks for the years of people and periods that have none. It costs money, so it
is never repeated by itself. Then the questions are made from what is on the timeline, without a model. The
thread is started like that of every job (see background.py), so that a restore is refused while it runs.
"""

import logging
import threading

from sqlalchemy.orm import Session

from quiz.cards.new_card import make_card
from quiz.categories import has_timeline
from quiz.db import session_scope
from quiz.generation.background import (
    NotesDeletedError,
    ProviderFactory,
    SessionFactory,
    card_maker_problem,
    get_source,
    thread_is_running,
)
from quiz.generation.timeline_questions import new_timeline_cards
from quiz.library import SourceKey, allow_ai_questions_again
from quiz.llm.base import LLMError, LLMProvider
from quiz.llm.timeline import MOST_THINGS_IN_A_SEARCH, look_up_years, read_timeline
from quiz.models import TimelineEntry, TimelineStatus, Topic
from quiz.preferences import load_preferences
from quiz.timeline.database import timeline_entries_of_topic
from quiz.timeline.entries import copy_lookups, things_to_look_up, uses_common_era

logger = logging.getLogger(__name__)

# Held from looking at what cards ask until the new timeline questions are saved. One lock for all topics, as
# a question can be about two of them.
_timeline_cards_lock = threading.Lock()


def is_running(topic_id: int) -> bool:
    """Whether the topic's job is still at work. All its notes can be read by then, with its questions not yet
    saved.
    """
    return thread_is_running(thread_key(topic_id))


def thread_key(topic_id: int) -> str:
    """What the thread of the topic's job is started with, see start_thread() in background.py."""
    return f"timeline-{topic_id}"


def run_timeline(
    session_factory: SessionFactory,
    make_card_maker: ProviderFactory,
    topic_id: int,
    can_search: bool = False,
) -> None:
    """Read the marked notes of the topic, look up the missing years, and make the questions that are new,
    also from a part of the notes. `can_search` is whether the card maker can search the internet.
    """
    all_read = read_marked_notes(session_factory, make_card_maker, topic_id)
    # Not right after a failure: a search costs money, and the next tap reads the rest first.
    look_up_missing_years(session_factory, make_card_maker, topic_id, can_search and all_read)
    try:
        add_timeline_cards(session_factory, topic_id)
    except Exception:
        # Nothing is saved about it: the panel sees that questions are still missing.
        logger.exception("Making the timeline questions of topic %s crashed", topic_id)


def read_marked_notes(
    session_factory: SessionFactory, make_card_maker: ProviderFactory, topic_id: int
) -> bool:
    """Read the notes of the topic that are marked as being read, until a request fails. Returns whether none
    failed.

    What goes wrong is shown on the topic page, because in a background thread it would vanish.
    """
    try:
        card_maker = None
        while source_key := next_notes(session_factory, topic_id):
            # Only made when there are notes to read, as a tap can also be only for a search.
            card_maker = card_maker or make_card_maker()
            try:
                read_into_timeline(session_factory, card_maker, source_key)
            except NotesDeletedError:
                logger.info("Note source %s was deleted, so it is not read", source_key.id)
        # Some are still marked when the topic was unmarked while its notes were read.
        mark_unread(session_factory, topic_id, "")
        return True
    except LLMError as error:
        logger.warning("Reading notes of topic %s for its timeline failed: %s", topic_id, error)
        mark_unread(session_factory, topic_id, card_maker_problem(error))
    except Exception as error:
        logger.exception("Reading notes of topic %s for its timeline crashed", topic_id)
        mark_unread(session_factory, topic_id, f"Something went wrong: {error}")
    return False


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
        copy_lookups(entries, timeline_entries_of_topic(source.topic))
        source.timeline_entries = entries
        source.timeline_status = TimelineStatus.READ


def years_to_look_up(db: Session, topic: Topic, can_search: bool) -> list[TimelineEntry]:
    """The people and periods whose years the next searches ask for. None with a card maker that can't search,
    with AI-chosen questions off, or for a topic without a timeline.
    """
    if not (can_search and has_timeline(topic) and load_preferences(db).ai_chosen_on):
        return []
    return things_to_look_up(timeline_entries_of_topic(topic))


def look_up_missing_years(
    session_factory: SessionFactory, make_card_maker: ProviderFactory, topic_id: int, can_search: bool
) -> None:
    """One search request for people and periods without a year, when there are any.

    What goes wrong is shown on the topic page. A failed search is not a result, so nothing is remembered.
    """
    with session_scope(session_factory) as db:
        topic = db.get(Topic, topic_id)
        if topic is None:
            return
        things = years_to_look_up(db, topic, can_search)[:MOST_THINGS_IN_A_SEARCH]
        topic_title = topic.title
        common_era = uses_common_era(timeline_entries_of_topic(topic))
    if not things:
        return

    try:
        # No database session is open during the request, which can take minutes.
        looked_up = look_up_years(make_card_maker(), topic_title, things, common_era)
        end_search(session_factory, topic_id, looked_up)
    except LLMError as error:
        logger.warning("Looking up years for the timeline of topic %s failed: %s", topic_id, error)
        end_search(session_factory, topic_id, [], str(error))
    except Exception as error:
        logger.exception("Looking up years for the timeline of topic %s crashed", topic_id)
        end_search(session_factory, topic_id, [], f"Something went wrong: {error}")


def end_search(
    session_factory: SessionFactory, topic_id: int, looked_up: list[TimelineEntry], error: str = ""
) -> None:
    """Save what the search found on the entries of the things that were asked, or why it failed."""
    with session_scope(session_factory) as db:
        topic = db.get(Topic, topic_id)
        if topic is None:
            return
        copy_lookups(timeline_entries_of_topic(topic), looked_up)
        topic.years_error = error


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


def add_timeline_cards(session_factory: SessionFactory, topic_id: int) -> int:
    """Save the questions that the topic's timeline has and no card asks yet, some of them about it and
    another topic, and return how many. No model is asked. 0 for a topic that is gone or has no timeline any
    more.
    """
    # The lock is let go after the database has saved the cards, or two calls could make the same question.
    with _timeline_cards_lock, session_scope(session_factory) as db:
        topic = db.get(Topic, topic_id)
        if topic is None or not has_timeline(topic):
            return 0
        new_cards = new_timeline_cards(db, topic)
        db.add_all(
            make_card(new.notes, new.card, other_source_id=new.other_notes and new.other_notes.id)
            for new in new_cards
        )
        if new_cards:
            allow_ai_questions_again(topic)
    return len(new_cards)
