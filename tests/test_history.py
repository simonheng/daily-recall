"""Tests for quiz/history.py: the answers of every quiz day."""

from datetime import UTC, date, datetime, timedelta

from quiz.cards.states import remove_card
from quiz.history import HistoryDay, HistoryPage, answers_on, history_page, newest_answered_day
from quiz.library import delete_topic
from quiz.models import Card, Rating, Review
from quiz.quiz_days import noon_of_quiz_day
from tests.factories import make_card, make_source, make_topic

TODAY = date(2026, 12, 28)


def add_card(db, title: str = "Meditations") -> Card:
    return make_card(db, make_source(db, make_topic(db, title=title)))


def add_answer(db, card: Card, answered_at: datetime | date, answer_text: str = "") -> None:
    """An answer given at a time, or at noon of a quiz day."""
    if not isinstance(answered_at, datetime):
        answered_at = noon_of_quiz_day(answered_at)
    db.add(Review(card=card, rating=Rating.GOOD, answer_text=answer_text, reviewed_at=answered_at))
    db.flush()


def days_ago(count: int) -> date:
    return TODAY - timedelta(days=count)


def days_of(page: HistoryPage) -> list[date]:
    return [history_day.day for history_day in page.days]


def test_days_come_newest_first_with_their_number_of_answers_and_each_topic_once(db):
    meditations, republic = add_card(db), add_card(db, "The Republic")
    add_answer(db, meditations, days_ago(1))
    noon = noon_of_quiz_day(TODAY)
    add_answer(db, republic, noon)
    add_answer(db, meditations, noon + timedelta(minutes=1))
    add_answer(db, republic, noon + timedelta(minutes=2))

    assert history_page(db, TODAY) == HistoryPage(
        days=[
            HistoryDay(TODAY, 3, ["The Republic", "Meditations"]),
            HistoryDay(days_ago(1), 1, ["Meditations"]),
        ],
        older_until=None,
    )


def test_without_answers_the_page_is_empty(db):
    assert history_page(db, TODAY) == HistoryPage(days=[], older_until=None)


def test_a_day_ends_at_four_in_the_morning(db, time_zone):
    card = add_card(db)
    add_answer(db, card, datetime(2026, 12, 28, 3, 59).astimezone(UTC), "night")
    add_answer(db, card, datetime(2026, 12, 28, 4, 0).astimezone(UTC), "morning")

    assert days_of(history_page(db, TODAY)) == [TODAY, days_ago(1)]
    assert [review.answer_text for review in answers_on(db, days_ago(1))] == ["night"]
    assert [review.answer_text for review in answers_on(db, TODAY)] == ["morning"]


def test_a_page_holds_thirty_days_ending_on_the_newest_day_with_answers(db):
    card = add_card(db)
    for count in [5, 34, 35]:
        add_answer(db, card, days_ago(count))

    page = history_page(db, TODAY)

    assert days_of(page) == [days_ago(5), days_ago(34)]
    assert page.older_until == days_ago(35)


def test_after_a_long_pause_the_page_still_shows_days(db):
    card = add_card(db)
    add_answer(db, card, days_ago(60))
    add_answer(db, card, days_ago(130))

    page = history_page(db, TODAY)
    assert days_of(page) == [days_ago(60)]
    assert page.older_until == days_ago(130)

    last_page = history_page(db, page.older_until)
    assert days_of(last_page) == [days_ago(130)]
    assert last_page.older_until is None


def test_going_back_page_by_page_gives_every_day_once(db):
    card = add_card(db)
    answered = [days_ago(count) for count in [0, 1, 29, 30, 31, 59, 60, 61, 200, 229, 230]]
    for day in answered:
        add_answer(db, card, day)

    shown = []
    until = TODAY
    while until is not None:
        page = history_page(db, until)
        shown += days_of(page)
        until = page.older_until

    assert shown == answered


def test_the_newest_answered_day_up_to_a_day(db):
    add_answer(db, add_card(db), days_ago(3))

    assert newest_answered_day(db, TODAY) == days_ago(3)
    assert newest_answered_day(db, days_ago(3)) == days_ago(3)
    assert newest_answered_day(db, days_ago(4)) is None


def test_the_answers_of_a_day_are_in_the_order_given_also_of_removed_cards(db):
    first, second = add_card(db), add_card(db, "The Republic")
    noon = noon_of_quiz_day(TODAY)
    add_answer(db, second, noon + timedelta(hours=3), "extra round")
    add_answer(db, first, noon, "first")
    add_answer(db, second, noon + timedelta(minutes=1), "second")
    remove_card(db, first)

    texts = [review.answer_text for review in answers_on(db, TODAY)]

    assert texts == ["first", "second", "extra round"]


def test_the_answers_of_a_deleted_topic_are_gone(db):
    kept, deleted = add_card(db), add_card(db, "The Republic")
    add_answer(db, kept, TODAY)
    add_answer(db, deleted, TODAY)
    add_answer(db, deleted, days_ago(1))

    delete_topic(db, deleted.topic)

    assert history_page(db, TODAY).days == [HistoryDay(TODAY, 1, ["Meditations"])]
    assert answers_on(db, days_ago(1)) == []
