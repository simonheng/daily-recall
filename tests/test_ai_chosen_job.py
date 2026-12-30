"""Tests for quiz/generation/ai_chosen_job.py: one search of the internet for one tap, and what is saved."""

import threading
from collections.abc import Callable

import pytest
from sqlalchemy import select

from quiz.generation.ai_chosen_job import run_ai_questions, start_ai_questions
from quiz.generation.job import INTERRUPTED_MESSAGE, cards_are_being_made, mark_interrupted_sources_failed
from quiz.library import count_ai_chosen_cards, known_questions, mark_ai_questions_started
from quiz.llm.base import LLMError, SearchedAnswer
from quiz.llm.fake import FakeProvider
from quiz.models import Card, NoteSource, SourceStatus, Topic
from quiz.question_types.kinds import Kind
from tests.factories import make_ai_chosen_card, make_card, make_source, make_topic
from tests.raw_cards import PAGE, PAGE_TITLES, ai_chosen_card

OLD_QUESTION = "Where was garum made?"


def found(*raw_cards: dict) -> SearchedAnswer:
    return SearchedAnswer({"cards": list(raw_cards)}, PAGE_TITLES)


def asking(question: str) -> dict:
    return ai_chosen_card(question=question)


class SearcherWithInterruption(FakeProvider):
    """Something else happens while the search runs."""

    def __init__(self, meanwhile: Callable[[], None], response: SearchedAnswer | Exception):
        super().__init__([response])
        self.meanwhile = meanwhile

    def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
        self.meanwhile()
        return super().search_and_complete_json(system, user, schema)


@pytest.fixture
def topic(db) -> Topic:
    """A topic with one card from its notes."""
    topic = make_topic(db, title="Roman food")
    make_card(db, make_source(db, topic), question=OLD_QUESTION)
    db.commit()
    return topic


def tap(db, topic: Topic) -> int:
    """What the route does before the job starts. Returns the id of the special source."""
    source = mark_ai_questions_started(db, db.get(Topic, topic.id))
    db.commit()
    return source.id


def search(db, session_factory, topic: Topic, searcher: FakeProvider) -> NoteSource:
    """One tap and its job. Returns the special source as it is afterwards."""
    source_id = tap(db, topic)
    run_ai_questions(session_factory, lambda: searcher, source_id)
    db.expire_all()
    return db.get(NoteSource, source_id)


def ai_chosen_cards(db) -> list[Card]:
    db.expire_all()
    return list(db.scalars(select(Card).where(Card.ai_chosen).order_by(Card.id)))


def test_a_tap_makes_the_special_source_and_a_second_one_uses_it_again(db, topic):
    first = tap(db, topic)
    second = tap(db, topic)

    assert first == second
    source = db.get(NoteSource, first)
    assert (source.ai_chosen, source.text, source.name) == (True, "", "AI-chosen questions")
    assert (source.status, source.error, source.nothing_left) == (SourceStatus.GENERATING, "", False)


def test_the_cards_that_were_found_are_saved_in_the_special_source(db, session_factory, topic):
    searcher = FakeProvider([found(ai_chosen_card())])

    source = search(db, session_factory, topic, searcher)

    assert (source.status, source.error, source.nothing_left) == (SourceStatus.DONE, "", False)
    [card] = ai_chosen_cards(db)
    assert (card.topic_id, card.source_id, card.kind) == (topic.id, source.id, Kind.MULTIPLE_CHOICE)
    assert card.question == "Which of these did cooks in ancient Rome not have?"
    assert card.answer == "Tomatoes"
    assert card.choices == ["Olive oil", "Garlic", "Tomatoes", "Cheese"]
    assert card.explanation == "Tomatoes come from the Americas."
    assert (card.web_url, card.web_title, card.source_quote) == (PAGE, "Tomato - Wikipedia", "")
    assert card.review_count == 0
    [call] = searcher.calls
    assert call.searched
    assert "Title: Roman food\n" in call.user
    assert "Make at most 5 cards." in call.user


def test_the_request_has_all_questions_of_the_topic_and_of_no_other(db, session_factory, topic):
    source = make_source(db, topic)
    make_card(db, source, question="Removed?").suspended = True
    make_card(db, source, question="Left out?").set_aside = True
    make_card(db, source, question="Two\nlines?")
    make_card(db, make_source(db, make_topic(db, title="Meditations")), question="Of another topic?")
    db.commit()
    searcher = FakeProvider([found()])

    search(db, session_factory, topic, searcher)

    [call] = searcher.calls
    sent = f"<questions>\n{OLD_QUESTION}\nRemoved?\nLeft out?\nTwo lines?\n</questions>"
    assert sent in call.user
    assert known_questions(db, topic.id) == [OLD_QUESTION, "Removed?", "Left out?", "Two lines?"]


def test_all_ai_chosen_cards_are_counted_also_removed_ones(db, topic):
    source = make_source(db, topic, ai_chosen=True)
    make_ai_chosen_card(db, source, question="Removed?").suspended = True
    make_ai_chosen_card(db, source, question="In the quiz?")

    assert count_ai_chosen_cards(db, topic.id) == 2


def test_a_question_the_topic_has_or_one_given_twice_is_not_saved(db, session_factory, topic):
    make_card(db, make_source(db, topic), question="Who ate lying down?").suspended = True
    db.commit()
    searcher = FakeProvider(
        [
            found(
                asking("where was GARUM made"),
                asking("Who ate lying down?!"),
                asking("Which bread was free?"),
                asking("Which bread was free"),
            )
        ]
    )

    search(db, session_factory, topic, searcher)

    assert [card.question for card in ai_chosen_cards(db)] == ["Which bread was free?"]


@pytest.mark.parametrize(
    "raw_cards", [[], [asking(OLD_QUESTION)]], ids=["the model gives none", "only known ones"]
)
def test_a_search_that_gives_nothing_new_leaves_nothing_more_to_find(db, session_factory, topic, raw_cards):
    source = search(db, session_factory, topic, FakeProvider([found(*raw_cards)]))

    assert (source.status, source.nothing_left) == (SourceStatus.DONE, True)
    assert ai_chosen_cards(db) == []


def test_known_questions_beside_refused_ones_do_not_show_that_nothing_is_left(db, session_factory, topic):
    refused = ai_chosen_card(question="Made up?", page_url="https://example.com/made-up")
    searcher = FakeProvider([found(asking(OLD_QUESTION), *[refused] * 4)])

    source = search(db, session_factory, topic, searcher)

    assert (source.status, source.error, source.nothing_left) == (SourceStatus.DONE, "", False)
    assert ai_chosen_cards(db) == []


def test_two_new_questions_are_not_the_end(db, session_factory, topic):
    searcher = FakeProvider([found(asking("First?"), asking("Second?"))])

    source = search(db, session_factory, topic, searcher)

    assert not source.nothing_left


def test_a_question_added_during_the_search_is_not_saved_again_and_more_can_be_found(
    db, session_factory, topic
):
    def add_a_card() -> None:
        with session_factory() as other_session:
            source = make_source(other_session, other_session.get(Topic, topic.id))
            make_card(other_session, source, question="Added meanwhile?")
            other_session.commit()

    searcher = SearcherWithInterruption(add_a_card, found(asking("added meanwhile")))

    source = search(db, session_factory, topic, searcher)

    assert (source.status, source.nothing_left) == (SourceStatus.DONE, False)
    assert ai_chosen_cards(db) == []


@pytest.mark.parametrize(
    "response, message",
    [
        (LLMError("The search on the internet found no pages. Try again later."), "found no pages"),
        (found(ai_chosen_card(page_url="https://example.com/made-up")), "None of the model's questions"),
        (RuntimeError("boom"), "Something went wrong: boom"),
    ],
    ids=["no pages", "only refused cards", "a crash"],
)
def test_a_failed_search_says_why_and_is_not_repeated(db, session_factory, topic, response, message):
    searcher = FakeProvider([response, found(ai_chosen_card())])

    source = search(db, session_factory, topic, searcher)

    assert (source.status, source.nothing_left) == (SourceStatus.FAILED, False)
    assert message in source.error
    assert len(searcher.calls) == 1
    assert ai_chosen_cards(db) == []


def test_the_message_of_the_model_is_told_as_it_is(db, session_factory, topic):
    searcher = FakeProvider([LLMError("Claude refused to answer this request.")])

    source = search(db, session_factory, topic, searcher)

    assert source.error == "Claude refused to answer this request."


def test_a_searcher_that_cannot_be_made_is_told_too(db, session_factory, topic):
    def make_searcher() -> FakeProvider:
        raise RuntimeError("no model")

    source_id = tap(db, topic)
    run_ai_questions(session_factory, make_searcher, source_id)

    db.expire_all()
    assert db.get(NoteSource, source_id).error == "Something went wrong: no model"


@pytest.mark.parametrize(
    "response", [found(ai_chosen_card()), LLMError("No answer.")], ids=["answered", "failed"]
)
def test_nothing_is_saved_for_a_topic_deleted_during_the_search(db, session_factory, topic, response):
    def delete_the_topic_and_add_another() -> None:
        with session_factory() as other_session:
            other_session.delete(other_session.get(Topic, topic.id))
            other_session.commit()
            # SQLite gives the ids of the deleted rows to new ones.
            new_topic = make_topic(other_session, title="Meditations")
            make_source(other_session, new_topic)
            make_source(other_session, new_topic, ai_chosen=True, status=SourceStatus.GENERATING)
            other_session.commit()

    searcher = SearcherWithInterruption(delete_the_topic_and_add_another, response)
    source_id = tap(db, topic)

    run_ai_questions(session_factory, lambda: searcher, source_id)

    db.expire_all()
    new_source = db.get(NoteSource, source_id)
    assert (new_source.status, new_source.error) == (SourceStatus.GENERATING, "")
    assert ai_chosen_cards(db) == []


def test_no_request_is_made_for_a_source_that_is_gone(session_factory):
    searcher = FakeProvider()

    run_ai_questions(session_factory, lambda: searcher, 999)

    assert searcher.calls == []


def test_a_search_in_the_background_counts_as_cards_being_made(db, session_factory, topic):
    release = threading.Event()

    def wait_for_the_test() -> FakeProvider:
        release.wait(timeout=5)
        return FakeProvider([found(ai_chosen_card())])

    source_id = tap(db, topic)
    thread = start_ai_questions(session_factory, wait_for_the_test, source_id)
    try:
        assert cards_are_being_made()
    finally:
        release.set()
        thread.join(timeout=5)

    assert not cards_are_being_made()
    assert len(ai_chosen_cards(db)) == 1


def test_a_search_interrupted_by_a_restart_has_a_message_of_its_own(db, session_factory, topic):
    notes_id = make_source(db, topic, status=SourceStatus.GENERATING).id
    special_id = tap(db, topic)

    mark_interrupted_sources_failed(session_factory)

    db.expire_all()
    special, notes = db.get(NoteSource, special_id), db.get(NoteSource, notes_id)
    assert (special.status, special.error) == (
        SourceStatus.FAILED,
        "The app was stopped before they were ready.",
    )
    assert (notes.status, notes.error) == (SourceStatus.FAILED, INTERRUPTED_MESSAGE)
