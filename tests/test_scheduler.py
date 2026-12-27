import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from quiz.models import Rating
from quiz.scheduler import apply_rating, new_card_schedule

NOW = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)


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
