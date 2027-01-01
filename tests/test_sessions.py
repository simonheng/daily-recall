from datetime import UTC, date, datetime, timedelta
from itertools import permutations
from random import Random

import pytest

from quiz.library import put_card_back
from quiz.models import Card, NoteSource, Rating, Review, StudyDay, Topic
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import LONG_KINDS
from quiz.quiz_days import quiz_day_bounds_in_utc, quiz_day_of
from quiz.scheduler import new_card_schedule
from quiz.sessions import (
    StreakSummary,
    build_daily_session,
    mark_session_finished,
    quiz_days_until,
    record_review,
    streak_summary,
)

# Midday on this computer's clock, so that a few minutes or hours earlier is the same day in every time zone.
NOW = datetime(2026, 12, 23, 12, 0).astimezone(UTC)
TODAY = date(2026, 12, 23)


@pytest.fixture
def source(db):
    topic = Topic(title="The Republic", author="Plato")
    note_source = NoteSource(topic=topic, name="Pasted notes", text="Notes")
    db.add(note_source)
    db.flush()
    return note_source


def add_card(
    db,
    source,
    *,
    kind=Kind.FREE_TEXT,
    due=NOW,
    review_count=0,
    suspended=False,
    created_at=NOW,
    ai_chosen=False,
) -> int:
    state_json, _ = new_card_schedule()
    card = Card(
        topic=source.topic,
        source=source,
        kind=kind,
        question="What is justice?",
        answer="Each part doing its own work.",
        source_quote="justice",
        fsrs_state=state_json,
        due=due,
        review_count=review_count,
        suspended=suspended,
        created_at=created_at,
        ai_chosen=ai_chosen,
        web_url="https://www.example.com/fact" if ai_chosen else "",
    )
    db.add(card)
    db.flush()
    return card.id


def add_review(db, card_id: int, reviewed_at: datetime) -> None:
    db.add(Review(card_id=card_id, rating=Rating.GOOD, reviewed_at=reviewed_at))
    db.flush()


# --- build_daily_session --------------------------------------------------------------------------


def orders_drawn(db, **options) -> set[tuple[int, ...]]:
    """The quizzes that different draws give. Seeded, so the test sees the same ones every time."""
    return {tuple(build_daily_session(db, NOW, randomness=Random(seed), **options)) for seed in range(200)}


def test_due_cards_come_first_those_due_longest_first_then_new_cards(db, source):
    new_later = add_card(db, source, created_at=NOW - timedelta(days=1))
    new_earlier = add_card(db, source, created_at=NOW - timedelta(days=2))
    due_recently = add_card(db, source, review_count=1, due=NOW - timedelta(hours=1))
    due_long_ago = add_card(db, source, review_count=3, due=NOW - timedelta(days=5))

    assert orders_drawn(db) == {
        (due_long_ago, due_recently, *new_ids) for new_ids in permutations([new_earlier, new_later])
    }


def test_cards_due_on_the_same_quiz_day_come_in_random_order_whatever_their_time(db, source):
    day_before = add_card(db, source, review_count=1, due=local_time(23, 3, 59))
    morning = add_card(db, source, review_count=1, due=local_time(23, 4))
    evening = add_card(db, source, review_count=4, due=local_time(23, 22))
    after_midnight = add_card(db, source, review_count=2, due=local_time(24, 3, 59))
    new_card = add_card(db, source)

    assert orders_drawn(db) == {
        (day_before, *same_day, new_card) for same_day in permutations([morning, evening, after_midnight])
    }


def test_new_cards_come_in_random_order_from_all_topics_ai_chosen_or_not(db, source):
    other_source = NoteSource(topic=Topic(title="Meditations"), name="Pasted notes", text="Notes")
    db.add(other_source)
    db.flush()
    card_ids = [
        add_card(db, source, created_at=NOW - timedelta(days=30)),
        add_card(db, other_source),
        add_card(db, source, kind=Kind.MULTIPLE_CHOICE, ai_chosen=True),
    ]

    assert orders_drawn(db) == set(permutations(card_ids))


def test_the_same_randomness_gives_the_same_quiz(db, source):
    for _ in range(8):
        add_card(db, source)

    first = build_daily_session(db, NOW, randomness=Random(1))

    assert build_daily_session(db, NOW, randomness=Random(1)) == first


def test_without_randomness_given_every_quiz_is_drawn_anew(db, source, real_draws):
    card_ids = [add_card(db, source) for _ in range(8)]

    quizzes = {tuple(build_daily_session(db, NOW)) for _ in range(20)}

    assert len(quizzes) > 1
    assert all(sorted(quiz) == card_ids for quiz in quizzes)


def test_how_many_cards_a_quiz_has_does_not_depend_on_the_draw(db, source):
    """The home page counts a draw of its own."""
    for _ in range(5):
        add_card(db, source)
    for kind in [Kind.DEFEND_VIEW, Kind.COMPARE_TOPICS]:
        add_card(db, source, kind=kind)

    for size in [1, 3, 6, 10]:
        assert len({len(quiz) for quiz in orders_drawn(db, size=size)}) == 1


def test_session_skips_suspended_cards_and_cards_not_yet_due(db, source):
    add_card(db, source, suspended=True)
    add_card(db, source, review_count=2, due=NOW - timedelta(days=1), suspended=True)
    add_card(db, source, review_count=1, due=NOW + timedelta(days=1))

    assert build_daily_session(db, NOW) == []


def test_a_card_that_is_set_aside_is_chosen_only_once_it_is_put_back(db, source):
    new_card = add_card(db, source)
    due_card = add_card(db, source, review_count=2, due=NOW - timedelta(days=1))
    for card_id in [new_card, due_card]:
        db.get(Card, card_id).set_aside = True
    db.flush()
    assert build_daily_session(db, NOW) == []

    put_card_back(db, db.get(Card, new_card))

    assert build_daily_session(db, NOW) == [new_card]


@pytest.mark.parametrize(
    ("due_in_days", "asked_in_days"),
    [(-20, 0), (3, 3)],
)
def test_a_removed_card_that_is_put_back_keeps_its_schedule_and_answers(
    db, source, due_in_days, asked_in_days
):
    card_id = add_card(db, source, review_count=2, due=NOW + timedelta(days=due_in_days), suspended=True)
    add_review(db, card_id, NOW - timedelta(days=30))
    card = db.get(Card, card_id)
    schedule = (card.due, card.fsrs_state, card.review_count)

    put_card_back(db, card)

    assert (card.due, card.fsrs_state, card.review_count) == schedule
    assert [review.rating for review in card.reviews] == [Rating.GOOD]
    if asked_in_days:
        assert build_daily_session(db, NOW) == []
    assert build_daily_session(db, NOW + timedelta(days=asked_in_days)) == [card_id]


def test_putting_back_a_card_that_is_removed_and_left_out_makes_it_a_normal_card(db, source):
    card = db.get(Card, add_card(db, source, suspended=True))
    card.set_aside, card.other_answer = True, "Fate."

    put_card_back(db, card)

    assert (card.suspended, card.set_aside, card.other_answer) == (False, False, "")
    assert build_daily_session(db, NOW) == [card.id]


def test_session_is_limited_to_size(db, source):
    due_ids = [add_card(db, source, review_count=1, due=NOW - timedelta(days=day)) for day in range(3, 0, -1)]
    new_ids = [add_card(db, source, created_at=NOW - timedelta(days=day)) for day in range(3, 0, -1)]

    assert orders_drawn(db, size=4) == {(*due_ids, new_id) for new_id in new_ids}
    assert orders_drawn(db, size=2) == {tuple(due_ids[:2])}


def test_new_cards_are_included_even_if_due_in_the_future(db, source):
    new_card = add_card(db, source, due=NOW + timedelta(days=3))

    assert build_daily_session(db, NOW) == [new_card]


# --- build_daily_session: long cards --------------------------------------------------------------


def test_long_card_comes_last_and_only_one_is_included(db, source):
    due_long = add_card(db, source, kind=Kind.DEFEND_VIEW, review_count=1, due=NOW - timedelta(days=9))
    add_card(db, source, kind=Kind.COMPARE_TOPICS, review_count=1, due=NOW - timedelta(days=8))
    due_short = add_card(db, source, review_count=1, due=NOW - timedelta(days=1))
    new_short = add_card(db, source)
    add_card(db, source, kind=Kind.COMPARE_TOPICS)

    assert build_daily_session(db, NOW) == [due_short, new_short, due_long]


def test_new_long_card_comes_last_even_when_more_short_cards_are_due_than_fit(db, source):
    due_ids = [add_card(db, source, review_count=1, due=NOW - timedelta(days=day)) for day in range(5, 0, -1)]
    new_long = add_card(db, source, kind=Kind.COMPARE_TOPICS)

    assert build_daily_session(db, NOW, size=3) == [due_ids[0], due_ids[1], new_long]


def test_due_long_card_goes_before_a_new_one(db, source):
    add_card(db, source, kind=Kind.COMPARE_TOPICS, created_at=NOW - timedelta(days=30))
    due_long = add_card(db, source, kind=Kind.DEFEND_VIEW, review_count=1, due=NOW - timedelta(days=1))

    assert build_daily_session(db, NOW) == [due_long]


def test_a_new_long_card_is_drawn_at_random(db, source):
    short = add_card(db, source, review_count=1, due=NOW - timedelta(days=1))
    long_ids = [add_card(db, source, kind=kind) for kind in [Kind.DEFEND_VIEW, Kind.COMPARE_TOPICS]]

    assert orders_drawn(db) == {(short, long_id) for long_id in long_ids}


def test_long_cards_due_on_the_same_quiz_day_are_drawn_at_random(db, source):
    morning = add_card(db, source, kind=Kind.DEFEND_VIEW, review_count=1, due=local_time(23, 5))
    evening = add_card(db, source, kind=Kind.COMPARE_TOPICS, review_count=1, due=local_time(23, 21))
    add_card(db, source, kind=Kind.COMPARE_TOPICS, review_count=1, due=NOW + timedelta(days=1))
    add_card(db, source, kind=Kind.COMPARE_TOPICS)

    assert orders_drawn(db) == {(morning,), (evening,)}


def test_long_card_that_is_removed_or_not_yet_due_does_not_take_a_place(db, source):
    add_card(db, source, kind=Kind.DEFEND_VIEW, suspended=True)
    add_card(db, source, kind=Kind.DEFEND_VIEW, review_count=1, due=NOW + timedelta(days=1))
    short_ids = [add_card(db, source) for _ in range(3)]

    assert sorted(build_daily_session(db, NOW, size=3)) == short_ids


def test_session_of_one_place_is_the_long_card(db, source):
    short = add_card(db, source, review_count=1, due=NOW - timedelta(days=1))
    assert build_daily_session(db, NOW, size=1) == [short]

    long_card = add_card(db, source, kind=Kind.DEFEND_VIEW)
    assert build_daily_session(db, NOW, size=1) == [long_card]


@pytest.mark.parametrize("answered_kind", [Kind.COMPARE_TOPICS, Kind.DEFEND_VIEW])
def test_no_long_card_when_one_was_answered_on_the_same_quiz_day(db, source, answered_kind):
    answered = add_card(db, source, kind=answered_kind, review_count=1, due=NOW + timedelta(days=5))
    add_card(db, source, kind=Kind.DEFEND_VIEW)
    short_ids = [add_card(db, source) for _ in range(3)]
    day_start, _ = quiz_day_bounds_in_utc(quiz_day_of(NOW))
    add_review(db, answered, day_start)

    # The last place, kept for a long card, goes to the short ones: there are only three.
    assert sorted(build_daily_session(db, NOW, size=4)) == short_ids


def test_long_card_is_back_the_day_after_one_was_answered(db, source):
    answered = add_card(db, source, kind=Kind.COMPARE_TOPICS, review_count=1, due=NOW + timedelta(days=5))
    waiting = add_card(db, source, kind=Kind.DEFEND_VIEW)
    day_start, _ = quiz_day_bounds_in_utc(quiz_day_of(NOW))
    add_review(db, answered, day_start - timedelta(seconds=1))

    assert build_daily_session(db, NOW) == [waiting]


@pytest.mark.parametrize("review_count", [0, 1], ids=["new", "due"])
def test_ai_chosen_cards_are_only_asked_while_they_are_switched_on(db, source, review_count):
    extra = add_card(db, source, kind=Kind.MULTIPLE_CHOICE, ai_chosen=True, review_count=review_count)
    normal = add_card(db, source, kind=Kind.MULTIPLE_CHOICE, review_count=review_count)

    assert build_daily_session(db, NOW, ai_chosen_on=False) == [normal]
    assert sorted(build_daily_session(db, NOW)) == [extra, normal]


def test_switched_off_kinds_leave_their_places_to_other_cards(db, source):
    due_long = add_card(db, source, kind=Kind.DEFEND_VIEW, review_count=1)
    new_long = add_card(db, source, kind=Kind.COMPARE_TOPICS)
    short_ids = [add_card(db, source) for _ in range(3)]

    two_short_ids = list(permutations(short_ids, 2))
    assert orders_drawn(db, size=3) == {(*short, due_long) for short in two_short_ids}
    without_defend_view = orders_drawn(db, size=3, switched_off_kinds=[Kind.DEFEND_VIEW])
    assert without_defend_view == {(*short, new_long) for short in two_short_ids}
    assert orders_drawn(db, size=3, switched_off_kinds=LONG_KINDS) == set(permutations(short_ids))


def test_answering_a_short_card_does_not_hold_back_a_long_one(db, source):
    short = add_card(db, source, review_count=1, due=NOW + timedelta(days=5))
    long_card = add_card(db, source, kind=Kind.DEFEND_VIEW)
    add_review(db, short, NOW)

    assert build_daily_session(db, NOW) == [long_card]


# --- build_daily_session: whole quiz days ----------------------------------------------------------


def local_time(day: int, hour: int, minute: int = 0) -> datetime:
    """A time on this computer's clock, in December 2026."""
    return datetime(2026, 12, day, hour, minute).astimezone(UTC)


def test_a_card_answered_in_the_evening_is_back_the_next_morning(db, source):
    card_id = add_card(db, source)
    record_review(db, card_id, Rating.AGAIN, "", local_time(23, 20))

    assert build_daily_session(db, local_time(23, 23)) == []
    assert build_daily_session(db, local_time(24, 8)) == [card_id]


@pytest.mark.parametrize(
    ("due", "now", "is_asked"),
    [
        (local_time(24, 4), local_time(24, 3, 59), False),
        (local_time(24, 4), local_time(24, 4), True),
        (local_time(25, 3, 59), local_time(24, 4), True),
        (local_time(25, 4), local_time(25, 3, 59), False),
    ],
)
def test_a_card_is_due_for_the_whole_quiz_day_of_its_due_time(db, source, due, now, is_asked):
    card_id = add_card(db, source, review_count=1, due=due)

    assert build_daily_session(db, now) == ([card_id] if is_asked else [])


def test_a_card_answered_today_is_not_asked_again_even_when_its_time_has_passed(db, source):
    card_id = add_card(db, source, review_count=1, due=NOW - timedelta(hours=1))
    add_review(db, card_id, NOW - timedelta(hours=2))

    assert build_daily_session(db, NOW) == []
    assert build_daily_session(db, NOW + timedelta(days=1)) == [card_id]


def test_a_card_answered_before_four_in_the_morning_can_be_asked_after_it(db, source):
    card_id = add_card(db, source, review_count=1, due=NOW)
    day_start, _ = quiz_day_bounds_in_utc(TODAY)
    add_review(db, card_id, day_start - timedelta(seconds=1))

    assert build_daily_session(db, NOW) == [card_id]


@pytest.mark.parametrize("minutes_later_each_day", [-5, 0, 5])
def test_a_card_is_asked_on_the_same_days_whatever_time_the_quiz_is(
    db, source, time_zone, minutes_later_each_day
):
    """Two months in which the clocks change. Rated "Not at all" the first time and "Well" after that."""
    card_id = add_card(db, source)
    asked_on = []

    for day in range(60):
        noon = datetime(2027, 3, 10, 12, 0) + timedelta(days=day)
        now = (noon + timedelta(minutes=minutes_later_each_day * day)).astimezone(UTC)
        if build_daily_session(db, now) == [card_id]:
            record_review(db, card_id, Rating.GOOD if asked_on else Rating.AGAIN, "", now)
            asked_on.append(day)

    assert asked_on == [0, 1, 3, 9, 26]


# --- quiz_days_until ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("due", "days"),
    [
        # A card never comes back on the day it is answered.
        (local_time(23, 23), 1),
        (local_time(24, 4), 1),
        (local_time(25, 3, 59), 1),
        (local_time(25, 4), 2),
    ],
)
def test_days_are_counted_in_quiz_days(due, days):
    assert quiz_days_until(due, local_time(23, 12)) == days


# --- record_review --------------------------------------------------------------------------------


def test_record_review_reschedules_and_saves_the_review(db, source):
    card_id = add_card(db, source)
    old_state = db.get(Card, card_id).fsrs_state

    record_review(db, card_id, Rating.GOOD, "my answer", NOW)

    card = db.get(Card, card_id)
    assert card.review_count == 1
    assert card.fsrs_state != old_state
    assert card.due.replace(tzinfo=UTC) > NOW
    review = db.query(Review).one()
    assert (review.card_id, review.rating, review.answer_text) == (card_id, Rating.GOOD, "my answer")


def test_reviewed_new_card_is_no_longer_new(db, source):
    card_id = add_card(db, source)
    record_review(db, card_id, Rating.GOOD, "", NOW)

    # Rated Good for the first time it comes back in two days, now as a due card rather than a new one.
    assert build_daily_session(db, NOW) == []
    assert build_daily_session(db, NOW + timedelta(days=2)) == [card_id]


def test_record_review_survives_a_reload_from_the_database(db, source):
    card_id = add_card(db, source)
    db.commit()
    db.expire_all()  # Loaded times are now naive, as SQLite returns them.

    record_review(db, card_id, Rating.GOOD, "", NOW)
    record_review(db, card_id, Rating.GOOD, "", NOW + timedelta(days=1))

    assert db.get(Card, card_id).review_count == 2


def test_record_review_for_missing_card_raises(db):
    with pytest.raises(ValueError):
        record_review(db, 999, Rating.GOOD, "", NOW)


# --- streaks --------------------------------------------------------------------------------------


def test_mark_session_finished_creates_one_study_day_with_the_review_count(db, source):
    card_id = add_card(db, source)
    day_start, _ = quiz_day_bounds_in_utc(TODAY)
    add_review(db, card_id, day_start + timedelta(hours=1))
    add_review(db, card_id, day_start - timedelta(minutes=1))  # yesterday, locally

    mark_session_finished(db, TODAY)
    mark_session_finished(db, TODAY)

    study_days = db.query(StudyDay).all()
    assert [(row.day, row.cards_reviewed) for row in study_days] == [(TODAY, 1)]


def test_streak_summary_with_no_history(db):
    assert streak_summary(db, TODAY) == StreakSummary(current=0, best=0, reviewed_today=0)


def mark_days(db, *days_ago: int) -> None:
    for offset in days_ago:
        db.add(StudyDay(day=TODAY - timedelta(days=offset)))
    db.flush()


def test_current_streak_counts_back_from_today(db):
    mark_days(db, 0, 1, 2, 4)

    assert streak_summary(db, TODAY).current == 3


def test_current_streak_counts_from_yesterday_while_today_is_not_done(db):
    mark_days(db, 1, 2)

    assert streak_summary(db, TODAY).current == 2


def test_streak_is_broken_by_a_missed_day(db):
    mark_days(db, 2, 3)

    assert streak_summary(db, TODAY).current == 0


def test_best_streak_is_the_longest_run_ever(db):
    mark_days(db, 0, 10, 11, 12, 13, 20, 21)

    summary = streak_summary(db, TODAY)
    assert summary.current == 1
    assert summary.best == 4


def test_without_a_finished_day_the_best_streak_has_no_end(db):
    summary = streak_summary(db, TODAY)

    assert (summary.best, summary.best_ended_on) == (0, None)


@pytest.mark.parametrize(
    "days_ago",
    [(0, 1), (0, 1, 10, 11), (1, 2), (1, 2, 10, 11)],
    ids=["the only one", "equals an older one", "today not done yet", "today not done, equals an older one"],
)
def test_the_best_streak_has_no_end_while_it_goes_on(db, days_ago):
    mark_days(db, *days_ago)

    summary = streak_summary(db, TODAY)

    assert (summary.best, summary.best_ended_on) == (2, None)


@pytest.mark.parametrize(
    ("days_ago", "ended_days_ago"),
    [((10, 11, 12, 0), 10), ((2, 3), 2), ((5, 6, 10, 11), 5), ((0, 5, 6, 10, 11), 5)],
    ids=["a new one is shorter", "a day was missed", "the later of two", "the later of two, with a new one"],
)
def test_a_best_streak_that_is_over_ended_on_its_last_day(db, days_ago, ended_days_ago):
    mark_days(db, *days_ago)

    assert streak_summary(db, TODAY).best_ended_on == TODAY - timedelta(days=ended_days_ago)


def test_reviewed_today_counts_reviews_in_the_quiz_day(db, source):
    card_id = add_card(db, source)
    day_start, day_end = quiz_day_bounds_in_utc(TODAY)
    add_review(db, card_id, day_start)
    add_review(db, card_id, day_end - timedelta(seconds=1))
    add_review(db, card_id, day_end)

    assert streak_summary(db, TODAY).reviewed_today == 2


def test_quiz_day_bounds_are_one_day_apart_in_utc():
    day_start, day_end = quiz_day_bounds_in_utc(date(2026, 6, 1))

    assert day_start.tzinfo == UTC
    assert day_end - day_start == timedelta(days=1)


@pytest.mark.parametrize(
    ("local_time", "expected_day"),
    [
        (datetime(2026, 6, 1, 23, 59), date(2026, 6, 1)),
        (datetime(2026, 6, 2, 0, 30), date(2026, 6, 1)),
        (datetime(2026, 6, 2, 3, 59), date(2026, 6, 1)),
        (datetime(2026, 6, 2, 4, 0), date(2026, 6, 2)),
    ],
)
def test_a_quiz_day_ends_at_four_in_the_morning(local_time, expected_day):
    assert quiz_day_of(local_time.astimezone()) == expected_day


def test_quiz_day_of_is_the_day_whose_bounds_contain_the_moment():
    day_start, day_end = quiz_day_bounds_in_utc(date(2026, 6, 1))

    assert quiz_day_of(day_start) == date(2026, 6, 1)
    assert quiz_day_of(day_end - timedelta(seconds=1)) == date(2026, 6, 1)
    assert quiz_day_of(day_end) == date(2026, 6, 2)
