"""The interface every LLM provider implements, and the factories that make the two the settings ask for."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from quiz.config import ModelChoice, Settings


class LLMError(Exception):
    """The LLM could not be reached or gave an unusable answer. The message is fit to show the user."""


class LLMProvider(Protocol):
    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        """Send a system and user prompt and return the model's answer as a dict matching `schema`."""
        ...


# The most searches of one request. Every search costs money.
MAX_SEARCHES = 3


@dataclass(frozen=True)
class SearchedAnswer:
    answer: dict
    page_titles: dict[str, str]  # By address: every page that the searches of this answer found.


class WebSearcher(Protocol):
    """What only some providers can do. Settings.can_search_the_web() says whether the card maker is one."""

    def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
        """Like LLMProvider.complete_json, but the model searches the internet before it answers."""
        ...


# Gets the tokens read and written by one request. Never raises.
TokenCounter = Callable[[int, int], None]


def ignore_tokens(read: int, written: int) -> None:
    """The counter of a provider whose tokens nobody counts."""


def token_number(value: object) -> int:
    """A number of tokens as a provider gave it. 0 for what it left out or is no whole number."""
    # type() and not isinstance(), because True is an int too.
    return value if type(value) is int and value > 0 else 0


def parse_json_object(text: str) -> dict:
    """The JSON object a model wrote as its answer. Raises LLMError when it is anything else."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise LLMError("The model's answer was not valid JSON.") from error
    if not isinstance(parsed, dict):
        raise LLMError("The model's answer was not a JSON object.")
    return parsed


def get_card_maker(settings: Settings, count_tokens: TokenCounter = ignore_tokens) -> LLMProvider:
    """The model that makes the cards from the notes."""
    return _make_provider(settings.card_maker(), settings, count_tokens)


def get_answer_checker(settings: Settings, count_tokens: TokenCounter = ignore_tokens) -> LLMProvider:
    """The model that judges what the reader types in a quiz."""
    return _make_provider(settings.answer_checker(), settings, count_tokens)


def _make_provider(choice: ModelChoice, settings: Settings, count_tokens: TokenCounter) -> LLMProvider:
    # Imported here so that using one provider never requires another's setup.
    if choice.provider == "mock":
        from quiz.llm.mock import MockProvider

        return MockProvider()

    if choice.provider == "anthropic":
        from quiz.llm.anthropic import AnthropicProvider

        return AnthropicProvider(
            api_key=settings.anthropic_api_key, model=choice.name, count_tokens=count_tokens
        )

    if choice.provider == "openai":
        from quiz.llm.openai import OpenAIProvider

        return OpenAIProvider(api_key=settings.openai_api_key, model=choice.name, count_tokens=count_tokens)

    from quiz.llm.ollama import OllamaProvider

    return OllamaProvider(base_url=choice.ollama_url, model=choice.name, count_tokens=count_tokens)
