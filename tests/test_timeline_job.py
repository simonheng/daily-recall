"""Reading the notes of a topic for its timeline, one after another."""

import re
import threading

import pytest
from sqlalchemy import select

from quiz.generation import job as generation_job
from quiz.generation.job import cards_are_being_made, mark_interrupted_sources_failed
from quiz.generation.timeline_job import is_running, run_timeline, start_timeline
from quiz.library import delete_note_source, delete_topic, mark_timeline_reading_started
from quiz.llm.base import LLMError, SearchedAnswer
from quiz.llm.fake import FakeProvider
from quiz.models import Card, NoteSource, SourceStatus, TimelineEntry, TimelineStatus, Topic
from quiz.preferences import save_preferences
from quiz.question_types.kinds import Kind
from tests.factories import make_source, make_topic
from tests.raw_cards import (
    SEARCHED_PAGE,
    ruler,
    search_result,
    things,
    undated_ruler,
    years_found,
)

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


def test_a_crash_while_the_questions_are_saved_is_logged(session_factory, monkeypatch, caplog):
    topic_id = add_topic(session_factory, THREE_NOTES)

    def crash(*args, **kwargs):
        raise RuntimeError("the disk is full")

    monkeypatch.setattr(generation_job, "make_card", crash)

    read(session_factory, topic_id, THREE)

    assert notes_of(session_factory) == [(TimelineStatus.READ, "")]
    assert question_count(session_factory) == 0
    (record,) = [record for record in caplog.records if record.levelname == "ERROR"]
    assert record.getMessage() == f"Making the timeline questions of topic {topic_id} crashed"
    assert str(record.exc_info[1]) == "the disk is full"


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


# --- Years that the notes don't have ---------------------------------------------------------------

KINGS_NOTES = "Henry VII ruled from 1485 to 1509. Stephen was a king. John was a king."
KINGS = things(ruler("Henry VII", "1485", "1509"), undated_ruler("Stephen"), undated_ruler("John"))
FOUND = search_result(years_found("Stephen", "1135", "1154"), years_found("John", "1199", "1216"))


def search(session_factory, topic_id: int, *responses, can_search: bool = True) -> FakeProvider:
    provider = FakeProvider(list(responses))
    run_timeline(session_factory, lambda: provider, topic_id, can_search)
    return provider


def searches_of(provider: FakeProvider) -> list[str]:
    """The names that each search asked for."""
    return [
        ", ".join(re.findall(r'"name": "([^"]*)"', call.user)) for call in provider.calls if call.searched
    ]


def years_of(session_factory) -> list[tuple[str, int | None, str, bool]]:
    """Name, first year, page and whether it was looked up, of all entries."""
    with session_factory() as db:
        entries = db.scalars(select(TimelineEntry).order_by(TimelineEntry.id))
        return [(e.name, e.start_year, e.web_url, e.looked_up) for e in entries]


def search_error(session_factory, topic_id: int) -> str:
    """Why the last search failed."""
    with session_factory() as db:
        return db.get(Topic, topic_id).years_error


def switch_ai_chosen_questions(db, on: bool) -> None:
    save_preferences(db, "10", list(Kind), list(Kind), "violet", on)


def test_one_tap_reads_the_notes_and_then_searches_once_for_the_missing_years(session_factory):
    topic_id = add_topic(session_factory, KINGS_NOTES)

    provider = search(session_factory, topic_id, KINGS, FOUND)

    assert [call.searched for call in provider.calls] == [False, True]
    assert searches_of(provider) == ["Stephen, John"]
    assert years_of(session_factory) == [
        ("Henry VII", 1485, "", False),
        ("Stephen", 1135, SEARCHED_PAGE, True),
        ("John", 1199, SEARCHED_PAGE, True),
    ]
    assert search_error(session_factory, topic_id) == ""
    assert question_count(session_factory) == 1


@pytest.mark.parametrize("why", ["nothing missing", "can't search", "switched off"])
def test_when_there_is_no_search(session_factory, why):
    topic_id = add_topic(session_factory, KINGS_NOTES)
    if why == "switched off":
        with session_factory() as db:
            switch_ai_chosen_questions(db, False)
            db.commit()
    answer = THREE if why == "nothing missing" else KINGS

    provider = search(session_factory, topic_id, answer, can_search=why != "can't search")

    assert searches_of(provider) == []
    assert search_error(session_factory, topic_id) == ""


@pytest.mark.parametrize("change", ["switched off", "unmarked"])
def test_no_search_when_that_changed_while_the_notes_were_read(session_factory, change):
    topic_id = add_topic(session_factory, KINGS_NOTES)

    def apply(db) -> None:
        if change == "switched off":
            switch_ai_chosen_questions(db, False)
        else:
            db.get(Topic, topic_id).categories = []

    provider = DuringTheFirstRequest(session_factory, apply, [KINGS, FOUND])

    run_timeline(session_factory, lambda: provider, topic_id, can_search=True)

    assert len(provider.calls) == 1


def test_no_search_after_a_reading_that_failed(session_factory):
    topic_id = add_topic(session_factory, KINGS_NOTES, SECOND_NOTES)

    provider = search(session_factory, topic_id, KINGS, LLMError("No answer."), FOUND)

    assert searches_of(provider) == []
    assert search_error(session_factory, topic_id) == ""


@pytest.mark.parametrize(
    "failure, message",
    [
        (LLMError("The connection broke off."), "The connection broke off."),
        (RuntimeError("boom"), "Something went wrong: boom"),
    ],
)
def test_a_failed_search_keeps_what_was_read_and_is_not_repeated(session_factory, failure, message):
    notes = THREE_NOTES + " Stephen was a king."
    topic_id = add_topic(session_factory, notes)
    answer = things(*THREE["things"], undated_ruler("Stephen"))

    provider = search(session_factory, topic_id, answer, failure, FOUND)

    assert len(provider.calls) == 2
    assert notes_of(session_factory) == [(TimelineStatus.READ, "")]
    assert question_count(session_factory) == 1
    assert search_error(session_factory, topic_id) == message
    assert years_of(session_factory)[-1] == ("Stephen", None, "", False)

    # The next tap asks again, as a failure is not a result.
    with session_factory() as db:
        mark_timeline_reading_started(db, db.get(Topic, topic_id))
        db.commit()
    again = search(session_factory, topic_id, search_result(years_found("Stephen", "1135", "1154")))

    assert searches_of(again) == ["Stephen"]
    assert search_error(session_factory, topic_id) == ""


def test_a_name_without_a_result_is_not_looked_up_again(session_factory):
    topic_id = add_topic(session_factory, KINGS_NOTES)
    search(session_factory, topic_id, KINGS, search_result(years_found("John", "1199", "1216")))

    again = search(session_factory, topic_id, FOUND)

    assert again.calls == []
    assert ("Stephen", None, "", True) in years_of(session_factory)


def test_one_search_asks_for_twelve_and_the_next_tap_for_the_rest(session_factory):
    names = [f"King {letter}" for letter in "ABCDEFGHIJKLMN"]
    topic_id = add_topic(session_factory, " ".join(f"{name} was a king." for name in names))
    answer = things(*[undated_ruler(name) for name in names])

    first = search(session_factory, topic_id, answer, search_result())
    second = search(session_factory, topic_id, search_result())
    third = search(session_factory, topic_id)

    assert searches_of(first) == [", ".join(names[:12])]
    assert searches_of(second) == [", ".join(names[12:])]
    assert third.calls == []


def test_new_notes_with_a_thing_that_was_looked_up_get_its_years_without_a_search(session_factory):
    topic_id = add_topic(session_factory, KINGS_NOTES)
    search(session_factory, topic_id, KINGS, FOUND)
    with session_factory() as db:
        make_source(db, db.get(Topic, topic_id), text="Stephen was a king.")
        db.commit()
        db.expire_all()
        mark_timeline_reading_started(db, db.get(Topic, topic_id))
        db.commit()

    provider = search(session_factory, topic_id, things(undated_ruler("Stephen")))

    assert searches_of(provider) == []
    with session_factory() as db:
        delete_note_source(db, first_notes(db))
        db.commit()
    assert years_of(session_factory) == [("Stephen", 1135, SEARCHED_PAGE, True)]


def test_notes_deleted_during_the_search_are_left_alone(session_factory):
    topic_id = add_topic(session_factory, KINGS_NOTES, SECOND_NOTES)

    def delete(db) -> None:
        delete_note_source(db, first_notes(db))

    provider = DuringTheSearch(session_factory, delete, [KINGS, SECOND, FOUND])

    run_timeline(session_factory, lambda: provider, topic_id, can_search=True)

    assert years_of(session_factory) == [("Henry VIII", 1509, "", False)]
    assert search_error(session_factory, topic_id) == ""


def test_a_topic_deleted_during_the_search_ends_it(session_factory):
    topic_id = add_topic(session_factory, KINGS_NOTES)
    provider = DuringTheSearch(
        session_factory, lambda db: delete_topic(db, db.get(Topic, topic_id)), [KINGS, FOUND]
    )

    run_timeline(session_factory, lambda: provider, topic_id, can_search=True)

    assert years_of(session_factory) == []


class DuringTheSearch(FakeProvider):
    """Changes the database while the search is out."""

    def __init__(self, session_factory, change, responses):
        super().__init__(responses)
        self.session_factory = session_factory
        self.change = change

    def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
        with self.session_factory() as db:
            self.change(db)
            db.commit()
        return super().search_and_complete_json(system, user, schema)


def test_the_thread_runs_while_the_search_is_out_and_blocks_a_restore(session_factory):
    topic_id = add_topic(session_factory, KINGS_NOTES)
    searching, release = threading.Event(), threading.Event()

    class Waiting(FakeProvider):
        def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
            searching.set()
            release.wait(timeout=5)
            return super().search_and_complete_json(system, user, schema)

    provider = Waiting([KINGS, FOUND])
    thread = start_timeline(session_factory, lambda: provider, topic_id, True)
    try:
        assert searching.wait(timeout=5)
        assert cards_are_being_made()
        assert is_running(topic_id)
    finally:
        release.set()
        thread.join(timeout=5)

    assert not is_running(topic_id)


def test_years_from_the_internet_are_written_as_the_notes_of_the_topic_write_them(session_factory):
    topic_id = add_topic(session_factory, "Sargon ruled from 721 to 705 BCE.", "Stephen was a king.")
    sargon = ruler("Sargon", "721", "705") | {
        "when": "from 721 to 705 BCE",
        "era": "BC",
        "quote": "Sargon ruled from 721 to 705 BCE",
    }
    found = search_result(years_found("Stephen", "1154", "1135", era="BC"))

    search(session_factory, topic_id, things(sargon), things(undated_ruler("Stephen")), found)

    with session_factory() as db:
        words = list(db.scalars(select(TimelineEntry.when_text).order_by(TimelineEntry.id)))
    assert words == ["from 721 to 705 BCE", "1154 - 1135 BCE"]
