"""Spaced-repetition scheduling with FSRS (the `fsrs` package).

A card's FSRS state is stored as JSON text in `Card.fsrs_state`; these functions turn it into the next state
and due time. Ratings are 1 (Again), 2 (Hard), 3 (Good) and 4 (Easy); the pages show other names for them (see
quiz/web/quiz_pages.py).

The schedule is in whole quiz days, because there is one quiz a day: a card that is due again after some
minutes would only come back the next day anyway, and the ratings would seem to do the same.

FSRS counts the days since the last answer in whole blocks of 24 hours. So it never sees a clock time, only
one fixed time for each quiz day: otherwise a quiz a few minutes earlier than the day before would count as
the same day, and the card would not move on.
"""

from datetime import UTC, date, datetime, time, timedelta

import fsrs

from quiz.models import Rating
from quiz.quiz_days import as_utc, noon_of_quiz_day, quiz_day_of

# One scheduler with the package's default parameters (90% desired retention). It holds no per-card state.
# No learning steps (they are minutes) and no fuzzing, which moves a due time a little at random: the same
# answer should always bring a card back on the same day, which the answer page of a tap question names.
_scheduler = fsrs.Scheduler(learning_steps=(), relearning_steps=(), enable_fuzzing=False)


def new_card_schedule() -> tuple[str, datetime]:
    """State for a card that has never been reviewed. It is due right away."""
    card = fsrs.Card()
    return card.to_json(), card.due


def apply_rating(state_json: str, rating: int, now: datetime) -> tuple[str, datetime]:
    """Apply a review with this rating at time `now`. Returns the new state and when the card is due next:
    at noon of the quiz day it comes back.
    """
    if rating not in list(Rating):
        raise ValueError(f"Rating must be 1, 2, 3 or 4, not {rating!r}")

    today = quiz_day_of(now)
    card = fsrs.Card.from_json(state_json)
    if card.last_review is not None:
        card.last_review = _time_fsrs_sees(quiz_day_of(card.last_review))
    updated_card, _review_log = _scheduler.review_card(
        card, fsrs.Rating(rating), review_datetime=_time_fsrs_sees(today)
    )

    # "Not at all" is always asked again the next day, also when FSRS would wait longer.
    due_day = today + timedelta(days=1) if rating == Rating.AGAIN else updated_card.due.date()
    updated_card.due = noon_of_quiz_day(due_day)
    updated_card.last_review = as_utc(now)
    return updated_card.to_json(), updated_card.due


def _time_fsrs_sees(quiz_day: date) -> datetime:
    """The same time for every quiz day. In UTC, which has no days of 23 or 25 hours."""
    return datetime.combine(quiz_day, time(hour=12), tzinfo=UTC)
