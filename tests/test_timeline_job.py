"""Reading the notes of a topic for its timeline, one after another."""

import threading

import pytest
from sqlalchemy import select

from quiz.generation.job import (
    cards_are_being_made,
    mark_interrupted_sources_failed,
)
from quiz.generation.timeline_job import run_timeline, start_timeline
from quiz.library import delete_note_source, delete_topic, mark_timeline_reading_started
from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.models import Card, NoteSource, SourceStatus, TimelineEntry, TimelineStatus, Topic
from tests.factories import make_source, make_topic
from tests.raw_cards import ruler, things

FIRST_NOTES = "Henry VII ruled from 1485 to 1509."
SECOND_NOTES = "Henry VIII ruled from 1509 to 1547."
FIRST = things(ruler("Henry VII", "1485", "1509", group="Tudors"))
SECOND = things(ruler("Henry VIII", "1509", "1547", group="Tudors"))


def add_topic(session_factory, *texts: str) -> int:
    """A history topic with these notes, all marked as being read, as a tap does."""
    with session_factory() as db:
        topic = make_topic(db, title="England")
        topic.categories = ["history"]
        for text in texts:
            make_source(db, topic, text=text)
        db.refresh(topic)
        mark_timeline_reading_started(db, topic)
        db.commit()
        return topic.id


def read(session_factory, topic_id: int, *responses) -> FakeProvider:
    provider = FakeProvider(list(responses))
    run_timeline(session_factory, lambda: provider, topic_id)
    return provider


def notes_of(session_factory) -> list[tuple[str, str]]:
    """Status and error of all notes, oldest first."""
    with session_factory() as db:
        sources = db.scalars(select(NoteSource).order_by(NoteSource.id))
        return [(source.timeline_status, source.timeline_error) for source in sources]


def names(session_factory) -> list[str]:
    with session_factory() as db:
        return list(db.scalars(select(TimelineEntry.name).order_by(TimelineEntry.id)))


def test_every_note_is_read_and_what_it_holds_is_saved(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES, SECOND_NOTES)

    provider = read(session_factory, topic_id, FIRST, SECOND)

    assert notes_of(session_factory) == [(TimelineStatus.READ, ""), (TimelineStatus.READ, "")]
    assert names(session_factory) == ["Henry VII", "Henry VIII"]
    # The second request knows the groups of the first notes.
    assert "Tudors" not in provider.calls[0].user
    assert "<groups>\nTudors\n</groups>" in provider.calls[1].user


def test_notes_that_are_not_marked_are_not_read(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES)
    with session_factory() as db:
        make_source(db, db.get(Topic, topic_id), text=SECOND_NOTES)
        db.commit()

    provider = read(session_factory, topic_id, FIRST, SECOND)

    assert len(provider.calls) == 1
    assert notes_of(session_factory) == [(TimelineStatus.READ, ""), (TimelineStatus.UNREAD, "")]


def test_a_failing_request_stops_the_reading_and_keeps_what_was_read(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES, SECOND_NOTES, "Third.")

    provider = read(session_factory, topic_id, FIRST, LLMError("Ollama timed out."), SECOND)

    problem = "There is a problem with the model that makes the cards. Ollama timed out."
    assert len(provider.calls) == 2
    assert notes_of(session_factory) == [(TimelineStatus.READ, ""), ("", problem), ("", problem)]
    assert names(session_factory) == ["Henry VII"]


def test_a_crash_is_shown_and_the_notes_are_unread(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES)

    read(session_factory, topic_id, RuntimeError("boom"))

    assert notes_of(session_factory) == [("", "Something went wrong: boom")]


def test_a_card_maker_that_cannot_be_made_is_shown(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES)

    def fail():
        raise RuntimeError("no key")

    run_timeline(session_factory, fail, topic_id)

    assert notes_of(session_factory) == [("", "Something went wrong: no key")]


class DuringTheFirstRequest(FakeProvider):
    """Changes the database while the first request is out."""

    def __init__(self, session_factory, change, responses):
        super().__init__(responses)
        self.session_factory = session_factory
        self.change = change

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        if not self.calls:
            with self.session_factory() as db:
                self.change(db)
                db.commit()
        return super().complete_json(system, user, schema)


def first_notes(db) -> NoteSource:
    return db.scalars(select(NoteSource).order_by(NoteSource.id)).first()


def test_notes_that_were_deleted_are_skipped(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES, SECOND_NOTES)
    provider = DuringTheFirstRequest(
        session_factory, lambda db: delete_note_source(db, first_notes(db)), [FIRST, SECOND]
    )

    run_timeline(session_factory, lambda: provider, topic_id)

    assert names(session_factory) == ["Henry VIII"]
    assert notes_of(session_factory) == [(TimelineStatus.READ, "")]


def test_a_deleted_topic_ends_it(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES, SECOND_NOTES)
    provider = DuringTheFirstRequest(
        session_factory, lambda db: delete_topic(db, db.get(Topic, topic_id)), [FIRST, SECOND]
    )

    run_timeline(session_factory, lambda: provider, topic_id)

    assert len(provider.calls) == 1
    assert names(session_factory) == []


def test_unmarking_the_topic_stops_further_reading(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES, SECOND_NOTES)

    def unmark(db) -> None:
        db.get(Topic, topic_id).categories = []

    provider = DuringTheFirstRequest(session_factory, unmark, [FIRST, SECOND])

    run_timeline(session_factory, lambda: provider, topic_id)

    assert len(provider.calls) == 1
    assert notes_of(session_factory) == [(TimelineStatus.READ, ""), ("", "")]


def test_deleting_notes_or_the_topic_takes_its_part_along(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES, SECOND_NOTES)
    read(session_factory, topic_id, FIRST, SECOND)

    with session_factory() as db:
        delete_note_source(db, first_notes(db))
        db.commit()
    assert names(session_factory) == ["Henry VIII"]

    with session_factory() as db:
        delete_topic(db, db.get(Topic, topic_id))
        db.commit()
    assert names(session_factory) == []


def test_it_runs_in_a_thread_that_blocks_a_restore(session_factory):
    topic_id = add_topic(session_factory, FIRST_NOTES)
    release = threading.Event()

    class Waiting(FakeProvider):
        def complete_json(self, system: str, user: str, schema: dict) -> dict:
            release.wait(timeout=5)
            return super().complete_json(system, user, schema)

    thread = start_timeline(session_factory, lambda: Waiting([FIRST]), topic_id)
    try:
        assert cards_are_being_made()
    finally:
        release.set()
        thread.join(timeout=5)

    assert names(session_factory) == ["Henry VII"]


def test_a_reading_left_by_a_restart_is_unread_again(session_factory):
    add_topic(session_factory, FIRST_NOTES)
    with session_factory() as db:
        make_source(db, make_topic(db), status=SourceStatus.DONE)
        db.commit()

    mark_interrupted_sources_failed(session_factory)

    assert notes_of(session_factory) == [("", "The app was stopped while reading them."), ("", "")]
    with session_factory() as db:
        # The cards of the notes are as they were.
        assert first_notes(db).status == SourceStatus.DONE


THREE_NOTES = "Henry VII ruled from 1485 to 1509. Henry VIII ruled from 1509 to 1547. " + (
    "Edward VI ruled from 1547 to 1553."
)
THREE = things(
    ruler("Henry VII", "1485", "1509"),
    ruler("Henry VIII", "1509", "1547"),
    ruler("Edward VI", "1547", "1553"),
)


def question_count(session_factory) -> int:
    with session_factory() as db:
        return len(db.scalars(select(Card)).all())


@pytest.mark.parametrize(
    "after", [[], [LLMError("No answer.")], [RuntimeError("boom")]], ids=["all read", "failed", "crashed"]
)
def test_the_questions_are_made_at_the_end_also_after_a_failure(session_factory, after):
    topic_id = add_topic(session_factory, THREE_NOTES, *["More."] * len(after))

    read(session_factory, topic_id, THREE, *after)

    assert question_count(session_factory) == 1


def test_no_questions_for_a_topic_that_was_unmarked_while_it_was_read(session_factory):
    topic_id = add_topic(session_factory, THREE_NOTES)

    def unmark(db) -> None:
        db.get(Topic, topic_id).categories = []

    provider = DuringTheFirstRequest(session_factory, unmark, [THREE])

    run_timeline(session_factory, lambda: provider, topic_id)

    assert question_count(session_factory) == 0
