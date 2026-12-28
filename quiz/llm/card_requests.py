"""Ask the language model for cards, and keep only the ones that pass the checks in quiz/cards/checks.py.

A puzzle or a view to defend that passes them is then judged by the model itself
(quiz/llm/puzzle_checks.py).

The prompts of the single types are with the types in quiz/question_types/, the rest is in
quiz/llm/card_prompts.py. quiz/generation/job.py decides what to ask for and saves the cards.
"""

import logging

from quiz.cards.checks import GeneratedCard, validate_generated_card
from quiz.llm.base import LLMProvider
from quiz.llm.card_prompts import GENERATION_PROMPT, SECTION_USER_PROMPT
from quiz.llm.puzzle_checks import check_puzzle
from quiz.question_types.compare_topics import COMPARISON_PROMPT, COMPARISON_USER_PROMPT
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import SPECIAL_PROMPTS, TYPES_BY_KIND

logger = logging.getLogger(__name__)


def generate_cards(provider: LLMProvider, topic_title: str, section: str) -> list[GeneratedCard]:
    """Ask the LLM for multiple-choice and free-text cards on one section, and return the valid ones.

    Raises LLMError when the LLM fails. Individual bad cards are dropped, not raised.
    """
    user_prompt = SECTION_USER_PROMPT.format(topic_title=topic_title, section=section)
    response = provider.complete_json(GENERATION_PROMPT.system, user_prompt, GENERATION_PROMPT.schema)
    return _valid_cards(_raw_cards(response), section)


def generate_special_card(
    provider: LLMProvider, kind: str, topic_title: str, section: str
) -> GeneratedCard | None:
    """Ask the LLM for one card of a kind from SPECIAL_KINDS, and for some kinds whether it is any good.

    None when the section does not suit this kind, the card is not valid or the LLM does not find it good.
    Raises LLMError when the LLM fails.
    """
    prompt = SPECIAL_PROMPTS[kind]
    user_prompt = SECTION_USER_PROMPT.format(topic_title=topic_title, section=section)
    response = provider.complete_json(prompt.system, user_prompt, prompt.schema)
    cards = _valid_cards(_raw_cards(response, kind), section)
    if not cards or not _is_good_puzzle(provider, cards[0], section):
        return None
    return cards[0]


def generate_comparison(
    provider: LLMProvider, topic_title: str, section: str, other_topic_title: str, other_section: str
) -> GeneratedCard | None:
    """Ask the LLM for a card that links sections of two topics. The card belongs to the first topic.

    None when there is nothing worth comparing or the card is not valid. Raises LLMError when the LLM fails.
    """
    user_prompt = COMPARISON_USER_PROMPT.format(
        topic_title=topic_title,
        section=section,
        other_topic_title=other_topic_title,
        other_section=other_section,
    )
    response = provider.complete_json(COMPARISON_PROMPT.system, user_prompt, COMPARISON_PROMPT.schema)
    cards = _valid_cards(_raw_cards(response, Kind.COMPARE_TOPICS), section, other_section)
    return cards[0] if cards else None


def _is_good_puzzle(provider: LLMProvider, card: GeneratedCard, section: str) -> bool:
    """Ask the LLM about a card of a type that has a puzzle check. Other cards are good as they are."""
    question_type = TYPES_BY_KIND[card.kind]
    if question_type.puzzle_check is None:
        return True
    puzzle = question_type.model_validate(card.content or {}).puzzle_text(card.answer)
    verdict = check_puzzle(provider, question_type.puzzle_check, card.question, puzzle, section)
    if not verdict.good:
        logger.info("Dropped card (not a good puzzle: %s): %r", verdict.reason, card)
    return verdict.good


def _raw_cards(response: dict, kind: str | None = None) -> list:
    """The unchecked cards in the LLM's answer. Give the kind when the LLM was asked for just one kind."""
    raw_cards = response.get("cards")
    if not isinstance(raw_cards, list):
        return []
    if kind is None:
        return raw_cards
    # As plain text, like the LLM writes it, so that the log of a dropped card stays readable.
    return [
        raw_card | {"kind": str(kind)} if isinstance(raw_card, dict) else raw_card for raw_card in raw_cards
    ]


def _valid_cards(raw_cards: list, section: str, other_section: str = "") -> list[GeneratedCard]:
    kept_cards = []
    for raw_card in raw_cards:
        check = validate_generated_card(raw_card, section, other_section)
        if check.card is None:
            logger.info("Dropped card (%s): %r", check.problem, raw_card)
        else:
            kept_cards.append(check.card)
    return kept_cards
