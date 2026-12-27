"""Topics, their note sources and their cards: database operations for the web pages and card generation.

Like quiz.sessions, these functions add and change rows but do not commit; the caller owns the transaction
(see quiz.db.session_scope).
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from quiz.models import Card, NoteSource, SourceStatus, Topic

PASTED_NOTES_NAME = "Pasted notes"

# Notes with one of these statuses still have cards coming.
UNFINISHED_STATUSES = (SourceStatus.PENDING, SourceStatus.GENERATING)


@dataclass
class TopicOverview:
    topic: Topic
    card_count: int


@dataclass(frozen=True)
class NotesInProgress:
    """Notes that cards are being made from, and how far that is."""

    source_id: int
    name: str
    status: str
    sections_done: int
    sections_total: int
    card_count: int


def list_topics(db: Session) -> list[TopicOverview]:
    """All topics, newest first, each with its number of active (not removed) cards."""
    topics = db.scalars(select(Topic).order_by(Topic.created_at.desc(), Topic.id.desc()))
    return [TopicOverview(topic=topic, card_count=count_active_cards(db, topic.id)) for topic in topics]


def count_active_cards(db: Session, topic_id: int) -> int:
    query = select(func.count(Card.id)).where(Card.topic_id == topic_id, Card.suspended.is_(False))
    return db.scalar(query) or 0


def active_card_counts_by_source(db: Session, topic_id: int) -> dict[int, int]:
    """For each note source of the topic: how many active cards it has. Sources without cards are absent."""
    query = (
        select(Card.source_id, func.count(Card.id))
        .where(Card.topic_id == topic_id, Card.suspended.is_(False))
        .group_by(Card.source_id)
    )
    return {source_id: card_count for source_id, card_count in db.execute(query)}


def notes_in_progress(db: Session, topic: Topic) -> list[NotesInProgress]:
    """The topic's notes that cards are still being made from, oldest first.

    Read from `topic.sources`, so whatever else is shown from those agrees with this, also when cards are
    done meanwhile.
    """
    unfinished = [source for source in topic.sources if source.status in UNFINISHED_STATUSES]
    card_counts = active_card_counts_by_source(db, topic.id)
    return [
        NotesInProgress(
            source_id=source.id,
            name=source.name,
            status=source.status,
            sections_done=source.sections_done,
            sections_total=source.sections_total,
            card_count=card_counts.get(source.id, 0),
        )
        for source in sorted(unfinished, key=lambda source: source.id)
    ]


def topics_in_progress(db: Session) -> list[Topic]:
    """The topics that cards are still being made for."""
    has_unfinished_notes = Topic.sources.any(NoteSource.status.in_(UNFINISHED_STATUSES))
    return list(db.scalars(select(Topic).where(has_unfinished_notes).order_by(Topic.id)))


def create_topic(db: Session, title: str, author: str) -> Topic:
    topic = Topic(title=title.strip(), author=author.strip())
    db.add(topic)
    db.flush()
    return topic


def update_topic(db: Session, topic: Topic, title: str, author: str) -> None:
    topic.title = title.strip()
    topic.author = author.strip()
    db.flush()


def delete_topic(db: Session, topic: Topic) -> None:
    """Delete the topic with its notes, cards, comparisons and reviews. Finished study days (streaks) stay."""
    db.delete(topic)
    db.flush()


def active_cards_of_topic(db: Session, topic_id: int) -> list[Card]:
    """The topic's cards in the order they were made, without the ones the user removed."""
    query = (
        select(Card)
        .where(Card.topic_id == topic_id, Card.suspended.is_(False))
        .order_by(Card.created_at, Card.id)
    )
    return list(db.scalars(query))


def add_note_source(db: Session, topic: Topic, name: str, text: str) -> NoteSource:
    """Store notes for a topic. Generating cards from them is started separately (see quiz.generation.job)."""
    source = NoteSource(topic_id=topic.id, name=name, text=text, status=SourceStatus.PENDING)
    db.add(source)
    db.flush()
    return source


@dataclass(frozen=True)
class SourceKey:
    """Which notes are meant. The id is not enough: SQLite gives the id of deleted notes to new ones."""

    id: int
    created_at: datetime


def find_source(db: Session, source_key: SourceKey) -> NoteSource | None:
    """The notes, or None when they were deleted, even if new notes got their id."""
    source = db.get(NoteSource, source_key.id)
    if source is None or source.created_at != source_key.created_at:
        return None
    return source


def delete_note_source(db: Session, source: NoteSource) -> None:
    """Delete the notes with their cards, the comparisons other topics made with them, and the reviews."""
    db.delete(source)
    db.flush()


def reset_source_for_regeneration(db: Session, source: NoteSource) -> None:
    """Delete the source's cards and reset its progress, so card generation can run again from scratch.

    Comparisons that other topics made with these notes go too. The new generation compares these notes with
    the other topics again, so keeping them would pile up near-identical questions.
    """
    for card in source.cards + source.comparison_cards:
        db.delete(card)
    source.status = SourceStatus.PENDING
    source.sections_total = 0
    source.sections_done = 0
    source.error = ""
    db.flush()


def topic_titles_of_card(card: Card) -> list[str]:
    """The card's topic, and for a comparison also the other topic."""
    if card.other_source is None:
        return [card.topic.title]
    return [card.topic.title, card.other_source.topic.title]


def remove_card(db: Session, card: Card) -> None:
    """Take the card out of all quizzes. Suspended, not deleted: deleting it would delete its reviews too."""
    card.suspended = True
    db.flush()
