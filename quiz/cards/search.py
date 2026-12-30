"""Search the cards of all topics, also the removed and left-out ones, for the page Topics.

A card is found when every word typed is the start of a word of its question or answer, of a clue or of its
passage, whatever the case, accents and punctuation. All cards are loaded and compared here: SQLite's LIKE
does not know accents, and clues are inside JSON.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from quiz.models import Card, Topic
from quiz.notes.texts import simplified_words
from quiz.question_types.base import QuestionType
from quiz.question_types.registry import load_content

MAX_FOUND_CARDS = 50
# Letters and digits. A shorter search would find nearly every card.
MIN_SEARCH_LENGTH = 2


@dataclass(frozen=True)
class FoundCard:
    card: Card
    content: QuestionType


@dataclass(frozen=True)
class SearchResult:
    # At most MAX_FOUND_CARDS of them.
    cards: list[FoundCard]
    total: int


def search_cards(db: Session, search: str) -> SearchResult | None:
    """The cards that have the words of `search`, or None when it is too short to search for."""
    words = simplified_words(search)
    if sum(len(word) for word in words) < MIN_SEARCH_LENGTH:
        return None
    all_cards = (FoundCard(card, load_content(card)) for card in _all_cards(db))
    found = [each for each in all_cards if _has_words(each, words)]
    return SearchResult(cards=found[:MAX_FOUND_CARDS], total=len(found))


def _all_cards(db: Session) -> list[Card]:
    """Topics in the order of the page Topics, and their cards in the order of the topic page."""
    query = (
        select(Card)
        .join(Card.topic)
        .order_by(Topic.created_at.desc(), Topic.id.desc(), Card.created_at, Card.id)
    )
    return list(db.scalars(query))


def _has_words(found: FoundCard, words: list[str]) -> bool:
    card, content = found.card, found.content
    texts = [card.question, card.answer, *content.editable_texts().values(), *content.fixed_texts().values()]
    searched = " ".join(simplified_words(" ".join(texts)))
    # The space before each word makes sure it is the start of a word.
    return all(f" {word}" in f" {searched}" for word in words)
