"""Asking a model for the normal cards of a section."""

from itertools import chain

from quiz.llm.base import LLMProvider
from quiz.llm.card_requests import generate_cards


def all_cards(provider: LLMProvider, topic_title: str, section: str) -> list:
    """Everything generate_cards yields, as one list."""
    return list(chain.from_iterable(generate_cards(provider, topic_title, section)))
