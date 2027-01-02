"""The answers of every quiz day, to look back at. It only reads.

It is made from the reviews, so the answers on deleted cards are not in it. Removed cards are only hidden
from quizzes, so theirs are.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.orm import Session, joinedload

from quiz.models import Card, Review, Topic
from quiz.quiz_days import quiz_day_bounds_in_utc, quiz_day_of

# The days of the calendar one page covers, not the days with answers.
DAYS_PER_PAGE = 30


@dataclass
class HistoryDay:
    day: date
    answer_count: int
    # In the order in which they came up.
    topic_titles: list[str]


@dataclass
class HistoryPage:
    # Newest first.
    days: list[HistoryDay]
    # Where the next page starts. None when this is the last one.
    older_until: date | None


def history_page(db: Session, until: date) -> HistoryPage:
    """The days with answers among the DAYS_PER_PAGE days that end on the newest one up to `until`."""
    # Counted back from a day with answers, so that a long pause does not give an empty page.
    newest_day = newest_answered_day(db, until)
    if newest_day is None:
        return HistoryPage(days=[], older_until=None)
    oldest_day = newest_day - timedelta(days=DAYS_PER_PAGE - 1)
    older_until = newest_answered_day(db, oldest_day - timedelta(days=1))
    return HistoryPage(days_between(db, oldest_day, newest_day), older_until)


def days_between(db: Session, oldest_day: date, newest_day: date) -> list[HistoryDay]:
    """The quiz days with answers from `oldest_day` to `newest_day`, both included, newest first."""
    start, _ = quiz_day_bounds_in_utc(oldest_day)
    _, end = quiz_day_bounds_in_utc(newest_day)
    query = (
        select(Review.reviewed_at, Topic.title)
        .join(Review.card)
        .join(Card.topic)
        .where(Review.reviewed_at >= start, Review.reviewed_at < end)
        .order_by(Review.reviewed_at, Review.id)
    )
    # Grouped here and not in SQL, which knows nothing of the time zone and summer time.
    titles_by_day: dict[date, list[str]] = {}
    for reviewed_at, topic_title in db.execute(query):
        titles_by_day.setdefault(quiz_day_of(reviewed_at), []).append(topic_title)
    return [
        HistoryDay(day, answer_count=len(titles), topic_titles=list(dict.fromkeys(titles)))
        for day, titles in sorted(titles_by_day.items(), reverse=True)
    ]


def newest_answered_day(db: Session, until: date) -> date | None:
    """The newest quiz day with answers, `until` or before it."""
    _, end = quiz_day_bounds_in_utc(until)
    newest_answer = db.scalar(select(func.max(Review.reviewed_at)).where(Review.reviewed_at < end))
    return quiz_day_of(newest_answer) if newest_answer is not None else None


def answered_on(quiz_day: date) -> ColumnElement[bool]:
    """The condition for the reviews given on a quiz day."""
    day_start, day_end = quiz_day_bounds_in_utc(quiz_day)
    return and_(Review.reviewed_at >= day_start, Review.reviewed_at < day_end)


def answers_on(db: Session, quiz_day: date) -> list[Review]:
    """The answers of a quiz day, in the order they were given."""
    query = (
        select(Review)
        .where(answered_on(quiz_day))
        .order_by(Review.reviewed_at, Review.id)
        # The page shows each card with its topic, which would else be asked for one answer at a time.
        .options(joinedload(Review.card).joinedload(Card.topic))
    )
    return list(db.scalars(query))
