import json
from datetime import UTC, datetime, time, timedelta, timezone

import fsrs
import pytest

from quiz.models import Rating
from quiz.quiz_days import quiz_day_of
from quiz.scheduler import apply_rating, new_card_schedule

NOW = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
ONE_DAY = timedelta(days=1)


def test_new_card_is_due_now_and_state_is_json():
    before = datetime.now(UTC)
    state_json, due = new_card_schedule()

    assert isinstance(json.loads(state_json), dict)
    assert due.tzinfo is not None
    assert before - timedelta(seconds=1) <= due <= datetime.now(UTC) + timedelta(seconds=1)


def test_rating_moves_the_due_date_into_the_future():
    state_json, _ = new_card_schedule()

    new_state_json, due = apply_rating(state_json, Rating.GOOD, NOW)

    assert due > NOW
    assert new_state_json != state_json


def test_easy_is_scheduled_later_than_again():
    state_json, _ = new_card_schedule()

    _, due_after_again = apply_rating(state_json, Rating.AGAIN, NOW)
    _, due_after_easy = apply_rating(state_json, Rating.EASY, NOW)

    assert due_after_easy > due_after_again


def test_repeated_good_ratings_grow_the_interval():
    state_json, _ = new_card_schedule()
    now = NOW
    intervals = []
    for _ in range(4):
        state_json, due = apply_rating(state_json, Rating.GOOD, now)
        intervals.append(due - now)
        now = due

    assert intervals[-1] > intervals[0]
    assert intervals[-1] >= timedelta(days=1)


def test_naive_and_other_timezone_times_are_treated_as_utc():
    state_json, _ = new_card_schedule()
    naive_now = NOW.replace(tzinfo=None)
    amsterdam_now = NOW.astimezone(timezone(timedelta(hours=1)))

    _, due_from_naive = apply_rating(state_json, Rating.AGAIN, naive_now)
    _, due_from_amsterdam = apply_rating(state_json, Rating.AGAIN, amsterdam_now)

    assert due_from_naive == due_from_amsterdam
    assert due_from_naive.tzinfo is not None


@pytest.mark.parametrize("bad_rating", [0, 5, -1])
def test_invalid_rating_is_rejected(bad_rating):
    state_json, _ = new_card_schedule()
    with pytest.raises(ValueError):
        apply_rating(state_json, bad_rating, NOW)


def assert_due_at_noon_of_a_later_quiz_day(due: datetime, now: datetime) -> None:
    assert due.astimezone().time() == time(12)
    assert quiz_day_of(due) > quiz_day_of(now)


def test_the_schedule_is_in_whole_days_and_leaves_nothing_to_chance():
    state_json, _ = new_card_schedule()
    now = NOW
    for rating in [Rating.GOOD, Rating.GOOD, Rating.GOOD, Rating.AGAIN, Rating.HARD, Rating.EASY]:
        outcomes = {apply_rating(state_json, rating, now) for _ in range(20)}

        ((state_json, due),) = outcomes
        assert_due_at_noon_of_a_later_quiz_day(due, now)
        now = due


def state_saved_with_steps(*ratings: Rating) -> str:
    """A state saved when the scheduler still had steps of minutes."""
    scheduler = fsrs.Scheduler()
    card = fsrs.Card()
    for rating in ratings:
        card, _review_log = scheduler.review_card(card, fsrs.Rating(rating), review_datetime=NOW)
    return card.to_json()


@pytest.mark.parametrize("rating", Rating)
@pytest.mark.parametrize(
    "old_ratings",
    [[Rating.AGAIN], [Rating.GOOD], [Rating.EASY, Rating.AGAIN]],
    ids=["learning-step-0", "learning-step-1", "relearning-step-0"],
)
def test_a_card_saved_with_a_step_goes_on_in_whole_days(old_ratings, rating):
    state_json = state_saved_with_steps(*old_ratings)
    assert json.loads(state_json)["step"] is not None
    tomorrow = NOW + ONE_DAY

    new_state_json, due = apply_rating(state_json, rating, tomorrow)

    assert json.loads(new_state_json)["step"] is None
    assert_due_at_noon_of_a_later_quiz_day(due, tomorrow)


# --- quiz days, not hours -------------------------------------------------------------------------


def local_time(day: int, hour: int, minute: int = 0) -> datetime:
    """A time on this computer's clock, in December 2026."""
    return datetime(2026, 12, day, hour, minute).astimezone(UTC)


def memory_and_due(state_json: str, rating: Rating, now: datetime) -> tuple[float, float, datetime]:
    """What an answer changes that matters later: not the clock time of the answer itself."""
    new_state_json, due = apply_rating(state_json, rating, now)
    new_state = json.loads(new_state_json)
    return new_state["stability"], new_state["difficulty"], due


def state_after(*answers: tuple[Rating, datetime]) -> str:
    state_json, _ = new_card_schedule()
    for rating, answered_at in answers:
        state_json, _ = apply_rating(state_json, rating, answered_at)
    return state_json


def what_fsrs_says(state_json: str, rating: Rating, now: datetime) -> fsrs.Card:
    """The answer of FSRS alone, with none of our rules about the due day."""
    scheduler = fsrs.Scheduler(learning_steps=(), relearning_steps=(), enable_fuzzing=False)
    card, _review_log = scheduler.review_card(
        fsrs.Card.from_json(state_json), fsrs.Rating(rating), review_datetime=now
    )
    return card


def test_a_card_is_due_at_noon_of_a_later_quiz_day_in_every_time_zone(time_zone):
    state_json, _ = new_card_schedule()
    for now in [local_time(23, 4), local_time(23, 23), local_time(24, 1), local_time(24, 3, 59)]:
        _, due = apply_rating(state_json, Rating.AGAIN, now)

        assert_due_at_noon_of_a_later_quiz_day(due, now)
        assert quiz_day_of(due) == quiz_day_of(now) + ONE_DAY


def test_23_or_25_hours_after_the_last_answer_is_one_day(time_zone):
    last_answer = local_time(10, 12)
    state_json = state_after((Rating.GOOD, last_answer))

    after_23_hours = memory_and_due(state_json, Rating.GOOD, last_answer + timedelta(hours=23))
    after_25_hours = memory_and_due(state_json, Rating.GOOD, last_answer + timedelta(hours=25))

    assert after_23_hours == after_25_hours


def test_an_answer_at_one_at_night_counts_for_the_evening_before(time_zone):
    state_json = state_after((Rating.GOOD, local_time(1, 12)))

    in_the_evening = memory_and_due(state_json, Rating.GOOD, local_time(10, 20))
    at_night = memory_and_due(state_json, Rating.GOOD, local_time(11, 1))

    assert at_night == in_the_evening
    # And it is the last answer of that evening for the next one too.
    after_evening = state_after((Rating.GOOD, local_time(10, 20)))
    after_night = state_after((Rating.GOOD, local_time(11, 1)))
    next_day = local_time(12, 12)
    assert memory_and_due(after_night, Rating.GOOD, next_day) == memory_and_due(
        after_evening, Rating.GOOD, next_day
    )


def test_a_card_saved_with_a_clock_time_and_a_step_counts_quiz_days_too(time_zone):
    card, _review_log = fsrs.Scheduler().review_card(
        fsrs.Card(), fsrs.Rating.Again, review_datetime=local_time(10, 20, 7)
    )
    state_json = card.to_json()

    early_next_day = memory_and_due(state_json, Rating.GOOD, local_time(11, 7))
    late_next_day = memory_and_due(state_json, Rating.GOOD, local_time(11, 23))
    the_same_day = memory_and_due(state_json, Rating.GOOD, local_time(10, 23))

    assert early_next_day == late_next_day
    assert early_next_day[0] != the_same_day[0]


def test_not_at_all_comes_back_the_next_quiz_day_also_for_a_card_known_for_long(time_zone):
    state_json = state_after(
        (Rating.EASY, local_time(1, 12) - timedelta(days=200)),
        (Rating.EASY, local_time(1, 12) - timedelta(days=190)),
        (Rating.EASY, local_time(1, 12) - timedelta(days=150)),
    )
    now = local_time(23, 12)
    plain = what_fsrs_says(state_json, Rating.AGAIN, now)
    assert plain.due - now > ONE_DAY

    stability, difficulty, due = memory_and_due(state_json, Rating.AGAIN, now)

    assert quiz_day_of(due) == quiz_day_of(now) + ONE_DAY
    # Only the day is ours: what FSRS remembers about the card stays.
    assert (stability, difficulty) == (plain.stability, plain.difficulty)


# --- minimum waits --------------------------------------------------------------------------------


def waits_in_quiz_days(*ratings: Rating) -> list[int]:
    """How long a new card waits after each answer, when each is given on the day the card is due."""
    state_json, _ = new_card_schedule()
    now = NOW
    waits = []
    for rating in ratings:
        state_json, due = apply_rating(state_json, rating, now)
        waits.append((quiz_day_of(due) - quiz_day_of(now)).days)
        now = due
    return waits


@pytest.mark.parametrize(("rating", "wait"), [(Rating.HARD, 1), (Rating.GOOD, 2), (Rating.EASY, 4)])
def test_the_shortest_wait_after_two_misses_depends_on_the_rating(rating, wait):
    assert waits_in_quiz_days(Rating.AGAIN, Rating.AGAIN, rating) == [1, 1, wait]


@pytest.mark.parametrize(
    ("ratings", "waits"),
    [([Rating.GOOD, Rating.GOOD], [2, 11]), ([Rating.EASY], [8])],
    ids=["good-twice", "easy"],
)
def test_a_longer_wait_from_fsrs_is_not_changed(ratings, waits):
    assert waits_in_quiz_days(*ratings) == waits


@pytest.mark.parametrize(("rating", "wait"), [(Rating.GOOD, 2), (Rating.EASY, 4)])
def test_a_minimum_wait_moves_only_the_due_day(time_zone, rating, wait):
    state_json = state_after((Rating.AGAIN, local_time(21, 12)), (Rating.AGAIN, local_time(22, 12)))
    now = local_time(23, 12)
    plain = what_fsrs_says(state_json, rating, now)
    assert plain.due - now == ONE_DAY

    new_state_json, due = apply_rating(state_json, rating, now)
    new_card = fsrs.Card.from_json(new_state_json)

    assert quiz_day_of(due) == quiz_day_of(now) + timedelta(days=wait)
    assert new_card.due == due
    assert new_card.last_review == now
    assert (new_card.stability, new_card.difficulty) == (plain.stability, plain.difficulty)


@pytest.mark.parametrize(("rating", "wait"), [(Rating.GOOD, 2), (Rating.EASY, 4)])
def test_a_minimum_wait_counts_from_the_evening_before_for_an_answer_at_night(time_zone, rating, wait):
    state_json = state_after((Rating.AGAIN, local_time(21, 12)), (Rating.AGAIN, local_time(22, 12)))
    at_one_at_night = local_time(24, 1)

    _, due = apply_rating(state_json, rating, at_one_at_night)

    assert_due_at_noon_of_a_later_quiz_day(due, at_one_at_night)
    assert quiz_day_of(due) == quiz_day_of(local_time(23, 12)) + timedelta(days=wait)
