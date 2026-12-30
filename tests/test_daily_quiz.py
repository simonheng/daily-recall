"""Today's quiz: starting it, its current card, answering and moving on."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from quiz.daily_quiz import (
    answer_current_card,
    current_card,
    is_being_asked,
    start_quiz,
    todays_quiz,
)
from quiz.models import Card, NoteSource, Rating, Review, StudyDay
from quiz.question_types.kinds import Kind
from quiz.quiz_days import quiz_day_of
from tests.factories import make_card, make_source, make_topic

# Midday on this computer's clock, so that a few minutes or hours earlier is the same day in every time zone.
NOW = datetime(2026, 12, 23, 12, 0).astimezone(UTC)
TODAY = date(2026, 12, 23)


@pytest.fixture
def source(db) -> NoteSource:
    return make_source(db, make_topic(db))


def add_cards(db, source: NoteSource, count: int) -> list[Card]:
    """New cards, in the order a quiz asks them."""
    return [make_card(db, source) for _ in range(count)]


def answer(db, quiz, now: datetime = NOW, rating: Rating = Rating.GOOD) -> None:
    answer_current_card(db, quiz, rating, "my answer", now)


def test_there_is_no_quiz_before_one_is_started(db, source):
    add_cards(db, source, 1)

    assert todays_quiz(db, TODAY) is None


def test_no_quiz_is_started_without_cards(db):
    assert start_quiz(db, NOW) is None
    assert todays_quiz(db, TODAY) is None


def test_starting_again_goes_on_with_the_same_quiz_also_when_there_are_new_cards(db, source):
    first, second = add_cards(db, source, 2)
    quiz = start_quiz(db, NOW)
    answer(db, quiz)
    add_cards(db, source, 3)

    quiz_again = start_quiz(db, NOW + timedelta(minutes=5))

    assert quiz_again.card_ids == [first.id, second.id]
    assert (quiz_again.position, quiz_again.total) == (2, 2)
    assert current_card(db, quiz_again) == second


def test_a_quiz_keeps_the_order_that_was_drawn_when_it_started(db, source, real_draws):
    cards = add_cards(db, source, 8)
    card_ids = list(start_quiz(db, NOW).card_ids)

    for minutes in range(1, 6):
        assert start_quiz(db, NOW + timedelta(minutes=minutes)).card_ids == card_ids

    assert sorted(card_ids) == [card.id for card in cards]


def test_after_a_finished_quiz_a_second_one_takes_its_place_without_the_cards_answered_today(db, source):
    (first,) = add_cards(db, source, 1)
    answer(db, start_quiz(db, NOW), rating=Rating.AGAIN)
    # As after an answer under the old schedule, which had a card back within minutes.
    first.due = NOW
    new_cards = add_cards(db, source, 2)

    second_quiz = start_quiz(db, NOW + timedelta(minutes=15))

    assert second_quiz.card_ids == [card.id for card in new_cards]
    assert (second_quiz.position, second_quiz.is_finished) == (1, False)
    assert todays_quiz(db, TODAY) == second_quiz


def test_a_second_quiz_has_no_long_card_when_one_was_answered_today(db, source):
    make_card(db, source)
    make_card(db, source, Kind.DEFEND_VIEW)
    quiz = start_quiz(db, NOW)
    answer(db, quiz)
    answer(db, quiz)
    make_card(db, source, Kind.DEFEND_VIEW)
    new_short = make_card(db, source)

    assert start_quiz(db, NOW + timedelta(minutes=5)).card_ids == [new_short.id]


def test_the_next_quiz_day_has_a_quiz_of_its_own(db, source):
    add_cards(db, source, 2)
    quiz = start_quiz(db, NOW)
    tomorrow = NOW + timedelta(days=1)

    assert todays_quiz(db, quiz_day_of(tomorrow)) is None
    tomorrows_quiz = start_quiz(db, tomorrow)

    assert tomorrows_quiz.day == TODAY + timedelta(days=1)
    assert todays_quiz(db, TODAY) == quiz


def test_removed_and_deleted_cards_are_skipped(db, source):
    removed, deleted, kept = add_cards(db, source, 3)
    quiz = start_quiz(db, NOW)
    removed.suspended = True
    db.delete(deleted)
    db.flush()

    assert current_card(db, quiz) == kept
    assert (quiz.position, quiz.total) == (3, 3)


def test_a_quiz_in_progress_skips_a_card_that_was_set_aside(db, source):
    left_out, kept = add_cards(db, source, 2)
    quiz = start_quiz(db, NOW)
    left_out.set_aside = True
    db.flush()

    assert current_card(db, quiz) == kept
    assert (quiz.position, quiz.total) == (2, 2)


def test_answering_the_last_card_finishes_the_quiz_and_the_day(db, source):
    first, second = add_cards(db, source, 2)
    quiz = start_quiz(db, NOW)
    answer(db, quiz)
    assert db.get(StudyDay, TODAY) is None

    answer(db, quiz)

    assert quiz.is_finished
    assert current_card(db, quiz) is None
    assert [review.card_id for review in db.scalars(select(Review))] == [first.id, second.id]
    assert db.get(StudyDay, TODAY).cards_reviewed == 2


def test_skipping_the_last_card_finishes_the_quiz_and_the_day_too(db, source):
    _first, second = add_cards(db, source, 2)
    quiz = start_quiz(db, NOW)
    answer(db, quiz)
    second.suspended = True

    assert current_card(db, quiz) is None

    assert quiz.is_finished
    assert db.get(StudyDay, TODAY).cards_reviewed == 1


def test_only_the_current_card_of_todays_quiz_is_being_asked(db, source):
    first, second = add_cards(db, source, 2)
    assert not is_being_asked(db, first.id, TODAY)

    quiz = start_quiz(db, NOW)

    assert is_being_asked(db, first.id, TODAY)
    assert not is_being_asked(db, second.id, TODAY)
    assert not is_being_asked(db, first.id, TODAY + timedelta(days=1))
    answer(db, quiz)
    assert is_being_asked(db, second.id, TODAY)
    answer(db, quiz)
    assert not is_being_asked(db, second.id, TODAY)


def test_asking_which_card_is_being_asked_does_not_move_the_quiz_on(db, source):
    first, second = add_cards(db, source, 2)
    quiz = start_quiz(db, NOW)
    first.suspended = True

    assert not is_being_asked(db, second.id, TODAY)
    assert quiz.cards_done == 0
