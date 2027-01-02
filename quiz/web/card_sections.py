"""The sections of cards on the page of a topic: which cards each one has, and what its list shows.

Every card of a topic is in exactly one section, the one section_of() names. A new section is one more entry
here and its rule there. "Left out" is not one of them: its cards are also found by the search of a section.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from quiz.cards.search import search_cards
from quiz.cards.states import all_cards_of_topic
from quiz.categories import has_timeline
from quiz.models import Card, Topic
from quiz.question_types.registry import TIMELINE_KINDS


@dataclass(frozen=True)
class CardSection:
    name: str  # In its address and in the ids of its parts on the page.
    title: str
    newest_first: bool = False
    # The main section is there also without cards, and its update brings the notes and the left-out cards.
    is_main: bool = False


NOTES_SECTION = CardSection("notes", "Cards from your notes", is_main=True)
AI_CHOSEN_SECTION = CardSection("ai-chosen", "AI-chosen cards", newest_first=True)
TIMELINE_SECTION = CardSection("timeline", "Timeline questions", newest_first=True)
# In the order they have on the page.
CARD_SECTIONS = {section.name: section for section in (NOTES_SECTION, AI_CHOSEN_SECTION, TIMELINE_SECTION)}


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
    if card.kind in TIMELINE_KINDS:
        return TIMELINE_SECTION
    return AI_CHOSEN_SECTION if card.is_web_fact else NOTES_SECTION


def show_page_sections(db: Session, topic: Topic) -> list[ShownSection]:
    """The sections on the page of the topic, in their order.

    A hidden one is on the page too, so that its first cards can appear without a reload. Timeline questions
    only come to a topic with a timeline, so another one has no place for them.
    """
    topic_cards = all_cards_of_topic(db, topic.id)
    shown = [_shown_section(section, topic_cards) for section in CARD_SECTIONS.values()]
    if has_timeline(topic):
        return shown
    return [each for each in shown if not (each.section == TIMELINE_SECTION and each.is_hidden)]


def show_section(db: Session, topic_id: int, section: CardSection, search: str = "") -> ShownSection:
    return _shown_section(section, all_cards_of_topic(db, topic_id), search)


def _shown_section(section: CardSection, topic_cards: list[Card], search: str = "") -> ShownSection:
    cards = [card for card in topic_cards if section_of(card) == section]
    active_cards = [card for card in cards if card.is_active]
    found = search_cards(cards, search)

    listed = active_cards if found is None else found
    return ShownSection(
        section=section,
        cards=listed[::-1] if section.newest_first else listed,
        active_count=len(active_cards),
        found_count=None if found is None else len(found),
        has_inactive_cards=len(active_cards) < len(cards),
        is_hidden=not section.is_main and not cards,
    )
