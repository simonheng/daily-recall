"""What the database has of the timeline: what was read from the notes, and the questions made from it. The
only module of this package that knows the database.

Like quiz.library, these functions change rows but do not commit; the caller owns the transaction
(see quiz.db.session_scope).
"""

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from quiz.categories import has_timeline
from quiz.models import ACTIVE_CARDS, Card, NoteSource, TimelineEntry, TimelineStatus, Topic
from quiz.question_types.registry import TIMELINE_KINDS


def other_timeline_topics(db: Session, topic: Topic) -> list[Topic]:
    """The other topics that have a timeline, newest first."""
    query = (
        select(Topic)
        .where(Topic.id != topic.id)
        .order_by(Topic.created_at.desc(), Topic.id.desc())
        # The timelines of all of them at once.
        .options(selectinload(Topic.sources).selectinload(NoteSource.timeline_entries))
    )
    return [other for other in db.scalars(query) if has_timeline(other)]


def timeline_entries_of_topic(topic: Topic) -> list[TimelineEntry]:
    """What all its notes hold for the timeline, in the order it was read, not merged yet."""
    return [entry for notes in topic.notes for entry in notes.timeline_entries]


def mark_timeline_reading_started(db: Session, topic: Topic) -> None:
    """Note that the topic's unread notes are being read for its timeline. The reading itself is started
    separately (see quiz.generation.timeline_job).
    """
    for notes in topic.notes:
        if notes.timeline_status != TimelineStatus.READ:
            notes.timeline_status = TimelineStatus.READING
            notes.timeline_error = ""
    # A new tap, so what went wrong with the last search for years is no longer news.
    topic.years_error = ""
    db.flush()


def count_timeline_cards(db: Session, topic_id: int) -> int:
    """Also removed ones, so the difference between two moments is exactly what is new."""
    query = select(func.count(Card.id)).where(Card.topic_id == topic_id, Card.kind.in_(TIMELINE_KINDS))
    return db.scalar(query) or 0


def timeline_cards_between_topics(db: Session, topic_id: int) -> list[Card]:
    """The timeline questions about this topic and another one, whichever of the two they belong to, also the
    removed ones.
    """
    query = (
        select(Card)
        .join(NoteSource, NoteSource.id == Card.other_source_id)
        .where(Card.kind.in_(TIMELINE_KINDS), or_(Card.topic_id == topic_id, NoteSource.topic_id == topic_id))
    )
    return list(db.scalars(query))


def has_active_timeline_cards(db: Session, topic_id: int) -> bool:
    """Whether the section "Timeline questions" of the topic lists any."""
    query = select(Card.id).where(Card.topic_id == topic_id, Card.kind.in_(TIMELINE_KINDS), *ACTIVE_CARDS)
    return db.scalar(query.limit(1)) is not None
