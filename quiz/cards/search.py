"""Search the cards of a topic, also the removed and left-out ones, for the field on its page.

A card is found when every word typed is the start of a word of its question or answer, of a clue or of its
passage, whatever the case, accents and punctuation. The topic's cards are loaded and compared here: SQLite's
LIKE does not know accents, and clues are inside JSON.
"""

from sqlalchemy.orm import Session

from quiz.library import all_cards_of_topic
from quiz.models import Card
from quiz.notes.texts import simplified_words
from quiz.question_types.registry import load_content

# Letters and digits. A shorter search would find nearly every card.
MIN_SEARCH_LENGTH = 2


def search_cards(db: Session, topic_id: int, search: str) -> list[Card] | None:
    """The topic's cards that have the words of `search`, or None when it is too short to search for."""
    words = simplified_words(search)
    if sum(len(word) for word in words) < MIN_SEARCH_LENGTH:
        return None
    return [card for card in all_cards_of_topic(db, topic_id) if _has_words(card, words)]


def _has_words(card: Card, words: list[str]) -> bool:
    content = load_content(card)
    texts = [card.question, card.answer, *content.editable_texts().values(), *content.fixed_texts().values()]
    searched = " ".join(simplified_words(" ".join(texts)))
    # The space before each word makes sure it is the start of a word.
    return all(f" {word}" in f" {searched}" for word in words)
