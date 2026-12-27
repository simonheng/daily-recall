"""Spaced-repetition scheduling with FSRS (the `fsrs` package).

A card's FSRS state is stored as JSON text in `Card.fsrs_state`; these functions turn it into the next state
and due time. Ratings are 1 (Again), 2 (Hard), 3 (Good) and 4 (Easy).
"""

from datetime import UTC, datetime

import fsrs

from quiz.models import Rating

# One scheduler with the package's default parameters (90% desired retention). It holds no per-card state.
_scheduler = fsrs.Scheduler()


def new_card_schedule() -> tuple[str, datetime]:
    """State for a card that has never been reviewed. It is due right away."""
    card = fsrs.Card()
    return card.to_json(), card.due


def apply_rating(state_json: str, rating: int, now: datetime) -> tuple[str, datetime]:
    """Apply a review with this rating at time `now`. Returns the new state and when the card is due next."""
    if rating not in list(Rating):
        raise ValueError(f"Rating must be 1, 2, 3 or 4, not {rating!r}")

    card = fsrs.Card.from_json(state_json)
    updated_card, _review_log = _scheduler.review_card(card, fsrs.Rating(rating), review_datetime=as_utc(now))
    return updated_card.to_json(), updated_card.due


def as_utc(moment: datetime) -> datetime:
    """FSRS needs timezone-aware UTC times. A naive time (as SQLite returns them) is taken to be UTC."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)
