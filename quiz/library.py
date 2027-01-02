"""Topics, their note sources and their cards: database operations for the web pages and card generation.

Like quiz.sessions, these functions add and change rows but do not commit; the caller owns the transaction
(see quiz.db.session_scope).
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from quiz.categories import has_timeline, known_categories
from quiz.models import (
    ACTIVE_CARDS,
    WEB_FACT_CARDS,
    Card,
    NoteSource,
    SourceStatus,
    TimelineEntry,
    TimelineStatus,
    Topic,
)
from quiz.notes.texts import one_line
from quiz.question_types.registry import TIMELINE_KINDS

PASTED_NOTES_NAME = "Pasted notes"
# The name of the special source of a topic, which holds its AI-chosen cards. No page shows it.
AI_QUESTIONS_NAME = "AI-chosen questions"

# Notes with one of these statuses still have cards coming.
UNFINISHED_STATUSES = (SourceStatus.PENDING, SourceStatus.GENERATING)

# Set aside while cards were made, and not removed by the user since.
LEFT_OUT_CARDS = (Card.set_aside.is_(True), Card.suspended.is_(False))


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
    left_out_count: int


def list_topics(db: Session) -> list[TopicOverview]:
    """All topics, newest first, each with its number of active cards: not removed and not set aside."""
    query = (
        select(Topic, func.count(Card.id))
        # An outer join, so that a topic without cards is there too.
        .outerjoin(Card, and_(Card.topic_id == Topic.id, *ACTIVE_CARDS))
        .group_by(Topic.id)
        .order_by(Topic.created_at.desc(), Topic.id.desc())
    )
    return [TopicOverview(topic=topic, card_count=card_count) for topic, card_count in db.execute(query)]


def active_card_counts_by_source(db: Session, topic_id: int) -> dict[int, int]:
    """For each note source of the topic: how many active cards were made from it. Sources without cards are
    absent. Without the timeline questions, which are not made with the notes' cards.
    """
    return _card_counts_by_source(db, topic_id, ACTIVE_CARDS)


def left_out_counts_by_source(db: Session, topic_id: int) -> dict[int, int]:
    """Like active_card_counts_by_source, for the cards that were set aside."""
    return _card_counts_by_source(db, topic_id, LEFT_OUT_CARDS)


def _card_counts_by_source(
    db: Session, topic_id: int, conditions: tuple[ColumnElement[bool], ...]
) -> dict[int, int]:
    query = (
        select(Card.source_id, func.count(Card.id))
        .where(Card.topic_id == topic_id, Card.kind.not_in(TIMELINE_KINDS), *conditions)
        .group_by(Card.source_id)
    )
    return {source_id: card_count for source_id, card_count in db.execute(query)}


def notes_in_progress(db: Session, topic: Topic) -> list[NotesInProgress]:
    """The topic's notes that cards are still being made from, oldest first.

    Read from `topic.notes`, so whatever else is shown from those agrees with this, also when cards are
    done meanwhile.
    """
    unfinished = [source for source in topic.notes if source.status in UNFINISHED_STATUSES]
    if not unfinished:
        return []
    card_counts = active_card_counts_by_source(db, topic.id)
    left_out_counts = left_out_counts_by_source(db, topic.id)
    return [
        NotesInProgress(
            source_id=source.id,
            name=source.name,
            status=source.status,
            sections_done=source.sections_done,
            sections_total=source.sections_total,
            card_count=card_counts.get(source.id, 0),
            left_out_count=left_out_counts.get(source.id, 0),
        )
        for source in unfinished
    ]


def topics_in_progress(db: Session) -> list[Topic]:
    """The topics that cards are still being made for."""
    # Not for the special source of the AI-chosen cards: a search for them makes no cards from notes.
    has_unfinished_notes = Topic.sources.any(
        and_(NoteSource.status.in_(UNFINISHED_STATUSES), NoteSource.ai_chosen.is_(False))
    )
    return list(db.scalars(select(Topic).where(has_unfinished_notes).order_by(Topic.id)))


def create_topic(db: Session, title: str, author: str, categories: list[str]) -> Topic:
    topic = Topic(title=title.strip(), author=author.strip(), categories=known_categories(categories))
    db.add(topic)
    db.flush()
    return topic


def update_topic(db: Session, topic: Topic, title: str, author: str, categories: list[str]) -> None:
    topic.title = title.strip()
    topic.author = author.strip()
    topic.categories = known_categories(categories)
    db.flush()


def delete_topic(db: Session, topic: Topic) -> None:
    """Delete the topic with its notes, cards, comparisons and reviews. Finished study days (streaks) stay."""
    db.delete(topic)
    db.flush()


def left_out_cards_of_topic(db: Session, topic_id: int) -> list[Card]:
    """The topic's cards that were set aside and not removed, oldest first."""
    return _cards_of_topic(db, topic_id, LEFT_OUT_CARDS)


def all_cards_of_topic(db: Session, topic_id: int) -> list[Card]:
    """All the topic's cards in the order they were made, also the removed and left-out ones."""
    return _cards_of_topic(db, topic_id, ())


def _cards_of_topic(db: Session, topic_id: int, conditions: tuple[ColumnElement[bool], ...]) -> list[Card]:
    query = select(Card).where(Card.topic_id == topic_id, *conditions).order_by(Card.created_at, Card.id)
    return list(db.scalars(query))


def add_note_source(db: Session, topic: Topic, name: str, text: str) -> NoteSource:
    """Store notes for a topic. Generating cards from them is started separately (see quiz.generation.job)."""
    source = NoteSource(topic_id=topic.id, name=name, text=text, status=SourceStatus.PENDING)
    db.add(source)
    db.flush()
    return source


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


def ai_chosen_source(topic: Topic) -> NoteSource | None:
    """The source that holds the topic's AI-chosen cards, or None before the first search for them."""
    return next((source for source in topic.sources if source.ai_chosen), None)


def mark_ai_questions_started(db: Session, topic: Topic) -> NoteSource:
    """Note that a search for AI-chosen questions runs for the topic, in its special source, which is made
    at the first search. The search itself is started separately (see quiz.generation.ai_chosen_job).
    """
    source = ai_chosen_source(topic)
    if source is None:
        source = NoteSource(name=AI_QUESTIONS_NAME, text="", ai_chosen=True)
        topic.sources.append(source)
    source.status = SourceStatus.GENERATING
    source.error = ""
    source.nothing_left = False
    db.flush()
    return source


def allow_ai_questions_again(topic: Topic) -> None:
    """Call it when cards were made from notes of the topic: after a search that found nothing new, the next
    one has something new to go by.
    """
    source = ai_chosen_source(topic)
    if source is not None:
        source.nothing_left = False


def has_cards(db: Session, topic_id: int) -> bool:
    """Whether the topic has any card, also a removed or left-out one."""
    query = select(Card.id).where(Card.topic_id == topic_id)
    return db.scalar(query.limit(1)) is not None


def known_questions(db: Session, topic_id: int) -> list[str]:
    """The questions of all the topic's cards, also removed and left-out ones, oldest first, each on one
    line.
    """
    return [one_line(card.question) for card in all_cards_of_topic(db, topic_id)]


def count_timeline_cards(db: Session, topic_id: int) -> int:
    """Also removed ones, as for count_ai_chosen_cards."""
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


def count_ai_chosen_cards(db: Session, topic_id: int) -> int:
    """The cards of "Generate 5 questions", also removed ones, so the difference between two moments is
    exactly what is new.
    """
    query = select(func.count(Card.id)).where(Card.topic_id == topic_id, *WEB_FACT_CARDS)
    return db.scalar(query) or 0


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

    Timeline questions stay, with their schedule and answers: they come from what was read for the timeline,
    which stays too.

    Comparisons that other topics made with these notes go too. The new generation compares these notes with
    the other topics again, so keeping them would pile up near-identical questions.
    """
    for card in source.cards + source.comparison_cards:
        if card.kind not in TIMELINE_KINDS:
            db.delete(card)
    source.status = SourceStatus.PENDING
    source.sections_total = 0
    source.sections_done = 0
    source.error = ""
    db.flush()


def topic_titles_of_card(card: Card) -> list[str]:
    """The card's topic, and for a card about two topics also the other one."""
    if card.other_source is None:
        return [card.topic.title]
    return [card.topic.title, card.other_source.topic.title]


def remove_card(db: Session, card: Card) -> None:
    """Take the card out of all quizzes. Suspended, not deleted: deleting it would delete its reviews too."""
    card.suspended = True
    db.flush()


def is_untouched(card: Card, question: str, answer: str) -> bool:
    """Never answered, still in the quiz, and still with these texts."""
    # Line by line, because a browser sends the text of a saved form with other line ends.
    texts_now = (card.question.splitlines(), card.answer.splitlines())
    return (
        card.review_count == 0
        and card.is_active
        and texts_now == (question.splitlines(), answer.splitlines())
    )


def set_card_aside(db: Session, card: Card, other_answer: str = "") -> None:
    """Keep a new card out of all quizzes. Does nothing when the user answered or removed it meanwhile.

    Give `other_answer` when an answer besides the card's may be right too; without it the card is a small
    detail.
    """
    if card.review_count == 0 and not card.suspended:
        card.set_aside = True
        card.other_answer = other_answer
        db.flush()


def put_card_back(db: Session, card: Card) -> None:
    """Make a card that was removed or set aside a normal card again. Its schedule and answers stay as they
    were. Doing it twice is fine.
    """
    card.suspended = False
    card.set_aside = False
    card.other_answer = ""
    db.flush()
