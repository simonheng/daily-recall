"""The state of a card, in the quiz, left out or removed: changing it, and a topic's cards by state.

Like quiz.library, these functions change rows but do not commit; the caller owns the transaction
(see quiz.db.session_scope).
"""

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from quiz.models import LEFT_OUT_CARDS, Card


def left_out_cards_of_topic(db: Session, topic_id: int) -> list[Card]:
    """The topic's cards that were set aside and not removed, oldest first."""
    return _cards_of_topic(db, topic_id, LEFT_OUT_CARDS)


def all_cards_of_topic(db: Session, topic_id: int) -> list[Card]:
    """All the topic's cards in the order they were made, also the removed and left-out ones."""
    return _cards_of_topic(db, topic_id, ())


def _cards_of_topic(db: Session, topic_id: int, conditions: tuple[ColumnElement[bool], ...]) -> list[Card]:
    query = select(Card).where(Card.topic_id == topic_id, *conditions).order_by(Card.created_at, Card.id)
    return list(db.scalars(query))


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
