"""The daily quiz session: which cards to ask, recording answers, and the streak.

These functions add and change rows but do not commit; the caller owns the transaction
(see quiz.db.session_scope).

Times are timezone-aware UTC. A quiz day runs from 4 in the morning to 4 in the morning (DAY_STARTS_AT), so a
quiz that goes on after midnight still counts for the evening it began. `today` is the current quiz day,
passed in by the caller. The time zone is that of the computer the app runs on; in Docker, what TZ says.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import Row, func, select
from sqlalchemy.orm import Session

from quiz.models import Card, Review, StudyDay
from quiz.question_types.registry import LONG_KINDS
from quiz.scheduler import apply_rating, as_utc

DAY_STARTS_AT = time(hour=4)


@dataclass
class StreakSummary:
    current: int
    best: int
    reviewed_today: int


def build_daily_session(
    db: Session, now: datetime, size: int = 10, switched_off_kinds: Collection[str] = ()
) -> list[int]:
    """Card ids for today's quiz: due reviews first (oldest due first), then new cards; `size` at most.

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
    """Id and kind of the cards reviewed before whose next review time has come, oldest due first."""
    query = (
        select(Card.id, Card.kind)
        .where(Card.suspended.is_(False), Card.review_count > 0, Card.due <= as_utc(now))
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


def record_review(db: Session, card_id: int, rating: int, answer_text: str, now: datetime) -> None:
    """Reschedule the card according to the rating and save the review."""
    card = db.get(Card, card_id)
    if card is None:
        raise ValueError(f"No card with id {card_id}")

    card.fsrs_state, card.due = apply_rating(card.fsrs_state, rating, now)
    card.review_count += 1
    db.add(Review(card_id=card.id, rating=rating, answer_text=answer_text, reviewed_at=as_utc(now)))
    db.flush()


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
    return StreakSummary(
        current=current_streak(study_days, today),
        best=longest_streak(study_days),
        reviewed_today=count_reviews_on(db, today),
    )


def current_streak(study_days: set[date], today: date) -> int:
    """Consecutive study days ending today, or ending yesterday if today's session is not finished yet."""
    day = today if today in study_days else today - timedelta(days=1)
    streak = 0
    while day in study_days:
        streak += 1
        day -= timedelta(days=1)
    return streak


def longest_streak(study_days: set[date]) -> int:
    longest = 0
    for day in study_days:
        is_first_day_of_a_run = day - timedelta(days=1) not in study_days
        if not is_first_day_of_a_run:
            continue
        run_length = 0
        while day + timedelta(days=run_length) in study_days:
            run_length += 1
        longest = max(longest, run_length)
    return longest


def count_reviews_on(db: Session, quiz_day: date) -> int:
    day_start, day_end = quiz_day_bounds_in_utc(quiz_day)
    query = select(func.count(Review.id)).where(Review.reviewed_at >= day_start, Review.reviewed_at < day_end)
    return db.scalar(query) or 0


def quiz_day_of(moment: datetime) -> date:
    """The quiz day at the given moment. Before 4 in the morning that is still the day before."""
    local_moment = as_utc(moment).astimezone()
    if local_moment.time() < DAY_STARTS_AT:
        return local_moment.date() - timedelta(days=1)
    return local_moment.date()


def quiz_day_bounds_in_utc(quiz_day: date) -> tuple[datetime, datetime]:
    """Start and end of a quiz day, as UTC times.

    Converted to UTC because SQLite stores times without their offset, and we store everything in UTC.
    """
    # astimezone() on a naive datetime treats it as local time in this computer's time zone.
    local_start = datetime.combine(quiz_day, DAY_STARTS_AT).astimezone()
    local_end = datetime.combine(quiz_day + timedelta(days=1), DAY_STARTS_AT).astimezone()
    return local_start.astimezone(UTC), local_end.astimezone(UTC)
