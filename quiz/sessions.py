"""The daily quiz session: which cards to ask, recording answers, and the streak.

These functions add and change rows but do not commit; the caller owns the transaction
(see quiz.db.session_scope).

Times are timezone-aware UTC. `today` is the current quiz day (see quiz/quiz_days.py), passed in by the
caller.

The schedule is in whole quiz days: a card is due for the whole quiz day in which its due time falls, so a
card answered in the evening that comes back the next day is also in a quiz early that morning.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import Row, func, select
from sqlalchemy.orm import Session

from quiz.models import Card, Review, StudyDay
from quiz.question_types.registry import LONG_KINDS
from quiz.quiz_days import as_utc, quiz_day_bounds_in_utc, quiz_day_of
from quiz.scheduler import apply_rating


@dataclass
class StreakSummary:
    current: int
    best: int
    reviewed_today: int
    # The last day of the best streak. None without a streak, and while the best one is still going on.
    best_ended_on: date | None = None


def build_daily_session(
    db: Session, now: datetime, size: int = 10, switched_off_kinds: Collection[str] = ()
) -> list[int]:
    """Card ids for a quiz started now: due reviews first (oldest due first), then new cards; `size` at most.

    Cards of the kinds switched off on the settings page are left out. They keep their schedule, so they come
    back when the kind is switched on again.

    The last place is kept for one long card, chosen in the same order, even when that leaves a due short card
    for the next day. Without a long card to ask, or when one was already answered today, short cards get all
    places.
    """
    cards = find_due_cards(db, now) + find_new_cards(db)
    cards = [card for card in cards if card.kind not in switched_off_kinds]

    short_card_ids = [card.id for card in cards if card.kind not in LONG_KINDS]
    long_card_ids = [card.id for card in cards if card.kind in LONG_KINDS]

    if not long_card_ids or long_card_answered_on(db, quiz_day_of(now)):
        return short_card_ids[:size]
    return short_card_ids[: size - 1] + long_card_ids[:1]


def find_due_cards(db: Session, now: datetime) -> list[Row]:
    """Id and kind of the cards reviewed before that are due on the current quiz day, oldest due first.

    A card already answered on this quiz day is left out, whatever its due time says: cards rated under the
    old schedule are due after minutes.
    """
    day_start, day_end = quiz_day_bounds_in_utc(quiz_day_of(now))
    answered_today = select(Review.card_id).where(
        Review.reviewed_at >= day_start, Review.reviewed_at < day_end
    )
    query = (
        select(Card.id, Card.kind)
        .where(
            Card.suspended.is_(False),
            Card.review_count > 0,
            Card.due < day_end,
            Card.id.not_in(answered_today),
        )
        .order_by(Card.due, Card.id)
    )
    return list(db.execute(query))


def find_new_cards(db: Session) -> list[Row]:
    """Id and kind of the cards never reviewed, oldest first."""
    query = (
        select(Card.id, Card.kind)
        .where(Card.suspended.is_(False), Card.review_count == 0)
        .order_by(Card.created_at, Card.id)
    )
    return list(db.execute(query))


def long_card_answered_on(db: Session, quiz_day: date) -> bool:
    day_start, day_end = quiz_day_bounds_in_utc(quiz_day)
    query = (
        select(Review.id)
        .join(Review.card)
        .where(Card.kind.in_(LONG_KINDS), Review.reviewed_at >= day_start, Review.reviewed_at < day_end)
        .limit(1)
    )
    return db.scalar(query) is not None


def record_review(
    db: Session, card_id: int, rating: int, answer_text: str, now: datetime, feedback: str = ""
) -> None:
    """Reschedule the card according to the rating and save the review."""
    card = db.get(Card, card_id)
    if card is None:
        raise ValueError(f"No card with id {card_id}")

    card.fsrs_state, card.due = apply_rating(card.fsrs_state, rating, now)
    card.review_count += 1
    review = Review(
        card_id=card.id,
        rating=rating,
        answer_text=answer_text,
        feedback=feedback,
        reviewed_at=as_utc(now),
    )
    db.add(review)
    db.flush()


def quiz_days_until(due: datetime, now: datetime) -> int:
    """How many quiz days from now a card with this due time comes back. At least 1: a card answered today is
    not asked again today.
    """
    return max(1, (quiz_day_of(due) - quiz_day_of(now)).days)


def mark_session_finished(db: Session, today: date) -> None:
    """Count `today` toward the streak. Calling it again on the same day just updates the review count."""
    study_day = db.get(StudyDay, today)
    if study_day is None:
        study_day = StudyDay(day=today)
        db.add(study_day)
    study_day.cards_reviewed = count_reviews_on(db, today)
    db.flush()


def streak_summary(db: Session, today: date) -> StreakSummary:
    """Current streak, best streak ever, and how many cards were reviewed today."""
    study_days = set(db.scalars(select(StudyDay.day)))
    current = current_streak(study_days, today)
    best, best_last_day = best_streak(study_days)
    # A streak as long as the best one counts as the best one, also when an older one was just as long.
    is_best_going_on = current == best
    return StreakSummary(
        current=current,
        best=best,
        reviewed_today=count_reviews_on(db, today),
        best_ended_on=None if is_best_going_on else best_last_day,
    )


def current_streak(study_days: set[date], today: date) -> int:
    """Consecutive study days ending today, or ending yesterday if today's session is not finished yet."""
    day = today if today in study_days else today - timedelta(days=1)
    streak = 0
    while day in study_days:
        streak += 1
        day -= timedelta(days=1)
    return streak


def best_streak(study_days: set[date]) -> tuple[int, date | None]:
    """Length and last day of the longest run of study days. Of two equally long runs, the later one.
    (0, None) without any study day.
    """
    best_length, best_last_day = 0, None
    run_length, previous_day = 0, None
    for day in sorted(study_days):
        follows_previous = day - timedelta(days=1) == previous_day
        run_length = run_length + 1 if follows_previous else 1
        if run_length >= best_length:
            best_length, best_last_day = run_length, day
        previous_day = day
    return best_length, best_last_day


def count_reviews_on(db: Session, quiz_day: date) -> int:
    day_start, day_end = quiz_day_bounds_in_utc(quiz_day)
    query = select(func.count(Review.id)).where(Review.reviewed_at >= day_start, Review.reviewed_at < day_end)
    return db.scalar(query) or 0
