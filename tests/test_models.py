from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from quiz.library import delete_note_source, delete_topic
from quiz.models import (
    WEB_FACT_CARDS,
    Card,
    NoteSource,
    Rating,
    Review,
    SourceStatus,
    Topic,
)
from quiz.question_types.kinds import Kind
from tests.factories import make_ai_chosen_card, make_card, make_source, make_topic


def test_topic_with_source_and_card_round_trips(db):
    topic = Topic(title="Meditations", author="Marcus Aurelius")
    source = NoteSource(topic=topic, name="Pasted notes", text="Some notes")
    card = Card(
        topic=topic,
        source=source,
        kind=Kind.FREE_TEXT,
        question="Q?",
        answer="A",
        source_quote="Some notes",
        fsrs_state="{}",
        due=datetime(2026, 1, 1, tzinfo=UTC),
    )
    db.add(card)
    db.commit()
    db.expire_all()

    saved = db.get(Topic, topic.id)
    assert saved.sources[0].cards[0].question == "Q?"
    assert saved.cards[0].suspended is False
    assert saved.cards[0].content is None
    assert saved.cards[0].other_source is None


def test_the_notes_of_a_topic_are_its_sources_without_the_one_of_the_ai_chosen_cards(db):
    topic = make_topic(db)
    first = make_source(db, topic)
    make_source(db, topic, text="", ai_chosen=True)
    second = make_source(db, topic)
    db.commit()
    db.expire_all()

    assert [source.id for source in topic.notes] == [first.id, second.id]
    assert (first.ai_chosen, first.nothing_left) == (False, False)


def test_only_a_card_with_a_page_of_its_own_is_a_web_fact(db):
    source = make_source(db, make_topic(db))
    from_notes = make_card(db, source)
    # A timeline question with a looked-up year has the mark, but keeps its links in the content.
    with_looked_up_year = make_card(db, source, kind=Kind.TIMELINE_ORDER, ai_chosen=True)
    web_fact = make_ai_chosen_card(db, source)

    assert [card.is_web_fact for card in [from_notes, with_looked_up_year, web_fact]] == [False, False, True]
    assert list(db.scalars(select(Card).where(*WEB_FACT_CARDS))) == [web_fact]


def test_rating_values_are_the_stored_ones():
    assert {rating.name: rating.value for rating in Rating} == {"AGAIN": 1, "HARD": 2, "GOOD": 3, "EASY": 4}


def test_source_status_values_are_the_stored_ones():
    assert [status.value for status in SourceStatus] == ["pending", "generating", "done", "failed"]


def test_stored_kind_and_status_equal_their_enum_members(db):
    source = NoteSource(topic=make_topic(db), name="Pasted notes", text="Some notes")
    db.add(source)
    db.flush()
    card = make_card(db, source, kind=Kind.ORDER_EVENTS)
    db.commit()
    db.expire_all()

    assert db.get(Card, card.id).kind == Kind.ORDER_EVENTS
    assert db.get(NoteSource, source.id).status == SourceStatus.PENDING


# --- Deleting the notes of a compare_topics card ---------------------------------------------------


@pytest.fixture
def comparison(db) -> Card:
    """A reviewed card that compares Meditations with The Republic. Both also have a card of their own."""
    meditations_notes = make_source(db, make_topic(db, title="Meditations"))
    republic_notes = make_source(db, make_topic(db, title="The Republic"))
    make_card(db, meditations_notes, kind=Kind.FREE_TEXT, question="Own card of Meditations")
    make_card(db, republic_notes, kind=Kind.FREE_TEXT, question="Own card of The Republic")

    card = make_card(db, meditations_notes, kind=Kind.COMPARE_TOPICS, question="Comparison")
    card.content = {"other_quote": "Justice is each part doing its own work."}
    card.other_source_id = republic_notes.id
    db.add(Review(card_id=card.id, rating=Rating.GOOD))
    db.commit()
    # Forget everything loaded so far, so the deletes work from the database like a new web request does.
    db.expire_all()
    return card


def questions_left(db) -> list[str]:
    db.commit()
    db.expire_all()
    return [card.question for card in db.query(Card).order_by(Card.id)]


def test_comparison_knows_both_sources_and_belongs_to_the_first_topic(db, comparison):
    assert comparison.source.topic.title == "Meditations"
    assert comparison.other_source.topic.title == "The Republic"
    assert comparison.content == {"other_quote": "Justice is each part doing its own work."}

    republic_notes = comparison.other_source
    assert republic_notes.comparison_cards == [comparison]
    assert [card.question for card in republic_notes.cards] == ["Own card of The Republic"]
    assert [card.question for card in republic_notes.topic.cards] == ["Own card of The Republic"]


def test_deleting_the_first_source_deletes_the_comparison(db, comparison):
    delete_note_source(db, comparison.source)

    assert questions_left(db) == ["Own card of The Republic"]
    assert db.query(Review).count() == 0


def test_deleting_the_second_source_deletes_the_comparison(db, comparison):
    delete_note_source(db, comparison.other_source)

    assert questions_left(db) == ["Own card of Meditations"]
    assert db.query(Review).count() == 0


def test_deleting_the_first_topic_deletes_the_comparison(db, comparison):
    delete_topic(db, comparison.source.topic)

    assert questions_left(db) == ["Own card of The Republic"]
    assert db.query(Review).count() == 0


def test_deleting_the_second_topic_deletes_the_comparison(db, comparison):
    delete_topic(db, comparison.other_source.topic)

    assert questions_left(db) == ["Own card of Meditations"]
    assert db.query(Review).count() == 0


def test_deleting_a_comparison_leaves_both_sources_and_their_own_cards(db, comparison):
    db.delete(comparison)

    assert questions_left(db) == ["Own card of Meditations", "Own card of The Republic"]
    assert db.query(NoteSource).count() == 2


def test_deleting_the_second_source_leaves_other_notes_of_that_topic_alone(db, comparison):
    other_notes_of_republic = make_source(db, comparison.other_source.topic)
    make_card(db, other_notes_of_republic, kind=Kind.FREE_TEXT, question="From other notes")

    delete_note_source(db, comparison.other_source)

    assert questions_left(db) == ["Own card of Meditations", "From other notes"]
