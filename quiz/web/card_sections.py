"""The sections of cards on the page of a topic: which cards each one has, and what its list shows.

Every card of a topic is in exactly one section, the one section_of() names. A new section is one more entry
here and its rule there. "Left out" is not one of them: its cards are also found by the search of a section.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from quiz.cards.search import search_cards
from quiz.library import all_cards_of_topic
from quiz.models import Card


@dataclass(frozen=True)
class CardSection:
    name: str  # In its address and in the ids of its parts on the page.
    title: str
    newest_first: bool = False
    # The main section is there also without cards, and its update brings the notes and the left-out cards.
    is_main: bool = False


NOTES_SECTION = CardSection("notes", "Cards from your notes", is_main=True)
AI_CHOSEN_SECTION = CardSection("ai-chosen", "AI-chosen cards", newest_first=True)
# In the order they have on the page.
CARD_SECTIONS = {section.name: section for section in (NOTES_SECTION, AI_CHOSEN_SECTION)}


@dataclass(frozen=True)
class ShownSection:
    section: CardSection
    cards: list[Card]  # The active cards, or what a search found.
    active_count: int
    found_count: int | None  # None without a search.
    has_inactive_cards: bool  # Removed or left-out ones, which only the search shows.
    # True when the section is not the main one and never had a card, also no removed one.
    is_hidden: bool


def section_of(card: Card) -> CardSection:
    return AI_CHOSEN_SECTION if card.ai_chosen else NOTES_SECTION


def show_section(db: Session, topic_id: int, section: CardSection, search: str = "") -> ShownSection:
    cards = [card for card in all_cards_of_topic(db, topic_id) if section_of(card) == section]
    active_cards = [card for card in cards if card.is_active]
    found = search_cards(db, topic_id, search)
    if found is not None:
        found = [card for card in found if section_of(card) == section]

    listed = active_cards if found is None else found
    return ShownSection(
        section=section,
        cards=listed[::-1] if section.newest_first else listed,
        active_count=len(active_cards),
        found_count=None if found is None else len(found),
        has_inactive_cards=len(active_cards) < len(cards),
        is_hidden=not section.is_main and not cards,
    )
