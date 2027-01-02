"""Ask the language model for cards, and keep only the ones that pass the checks in quiz/cards/checks.py.

Some cards that pass them are then judged by the model itself: a puzzle or a view to defend
(quiz/llm/puzzle_checks.py), and the answer of a free-text card (quiz/question_types/free_text.py), which
may also be shortened.

The prompts of the single types are with the types in quiz/question_types/, the rest is in
quiz/llm/card_prompts.py. quiz/generation/card_job.py decides what to ask for and saves the cards.
"""

import logging
from collections.abc import Iterator
from dataclasses import replace

from quiz.cards.checks import GeneratedCard, InvalidCardError, validate_generated_card
from quiz.llm.base import LLMError, LLMProvider
from quiz.llm.card_prompts import (
    GENERATION_PROMPT,
    SECTION_AFTER_ANOTHER_USER_PROMPT,
    SECTION_USER_PROMPT,
)
from quiz.llm.puzzle_checks import check_puzzle
from quiz.question_types.compare_topics import COMPARISON_PROMPT, COMPARISON_USER_PROMPT
from quiz.question_types.free_text import check_answer, shorten_answer
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import SPECIAL_PROMPTS, TYPES_BY_KIND

logger = logging.getLogger(__name__)


def generate_cards(
    provider: LLMProvider, topic_title: str, section: str, previous_section: str = ""
) -> Iterator[list[GeneratedCard]]:
    """Ask the LLM for multiple-choice and free-text cards on one section, and yield the good ones.

    `previous_section` is the one before it in the same notes, only to know who the notes are about. Quotes
    are looked for in `section` alone, so a card about the previous one is dropped.

    They come in lists of cards that are ready to save, not in one list, because every free-text card costs
    requests of its own: the caller can save what is ready before a later request fails, and stop asking.
    First come the cards that need no more requests, then [card] or [] for each free-text card. An empty
    list still tells the caller that a card is done with.

    Raises LLMError when the LLM fails. Individual bad cards are dropped, not raised.
    """
    user_prompt = _normal_cards_user_prompt(topic_title, section, previous_section)
    response = provider.complete_json(GENERATION_PROMPT.system, user_prompt, GENERATION_PROMPT.schema)
    cards = _valid_cards(_raw_cards(response), section)

    yield [card for card in cards if card.kind != Kind.FREE_TEXT]
    for card in cards:
        if card.kind == Kind.FREE_TEXT:
            fitting_card = _with_fitting_answer(provider, card)
            yield [fitting_card] if fitting_card else []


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


def checked_free_text_card(provider: LLMProvider, raw_card: dict, section: str) -> GeneratedCard | None:
    """A free-text card for one that was made apart from the others, after the same checks: its quote is in
    the section and its answer fits the question, perhaps after shortening. None when it does not pass.

    Raises LLMError when the LLM fails.
    """
    cards = _valid_cards([raw_card | {"kind": str(Kind.FREE_TEXT)}], section)
    if not cards:
        return None
    return _with_fitting_answer(provider, cards[0])


def _normal_cards_user_prompt(topic_title: str, section: str, previous_section: str) -> str:
    if not previous_section:
        return SECTION_USER_PROMPT.format(topic_title=topic_title, section=section)
    return SECTION_AFTER_ANOTHER_USER_PROMPT.format(
        topic_title=topic_title, before=previous_section, section=section
    )


def _with_fitting_answer(provider: LLMProvider, card: GeneratedCard) -> GeneratedCard | None:
    """The free-text card, with a shorter answer when that can be done well. None when it is no good."""
    check = check_answer(provider, card.question, card.answer)
    if check.fits_as_it_is:
        return card
    if not check.can_be_shortened:
        logger.info("Dropped card (answer does not fit: %s): %r", check.problem, card)
        return None

    shorter = shorten_answer(provider, card.question, card.answer, check.not_asked)
    if shorter is None:
        # Something extra in an answer is better than no card.
        logger.info(
            "Kept the whole answer of a card (not asked for: %s, but no clean cut): %r", check.not_asked, card
        )
        return card
    logger.info("Shortened the answer of a card from %r to %r", card.answer, shorter)
    return replace(card, answer=shorter)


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
    """The unchecked cards in the LLM's answer. Give the kind when the LLM was asked for just one kind.

    Raises LLMError when the answer has no list of cards. An empty list is an answer: no cards.
    """
    raw_cards = response.get("cards")
    if not isinstance(raw_cards, list):
        raise LLMError("The model's answer has no list of cards.")
    if kind is None:
        return raw_cards
    # As plain text, like the LLM writes it, so that the log of a dropped card stays readable.
    return [
        raw_card | {"kind": str(kind)} if isinstance(raw_card, dict) else raw_card for raw_card in raw_cards
    ]


def _valid_cards(raw_cards: list, section: str, other_section: str = "") -> list[GeneratedCard]:
    kept_cards = []
    for raw_card in raw_cards:
        try:
            kept_cards.append(validate_generated_card(raw_card, section, other_section))
        except InvalidCardError as problem:
            logger.info("Dropped card (%s): %r", problem, raw_card)
    return kept_cards
