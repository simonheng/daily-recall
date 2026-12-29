"""The interface every LLM provider implements, and the factories that make the two the settings ask for."""

import json
from typing import Protocol

from quiz.config import ModelChoice, Settings


class LLMError(Exception):
    """The LLM could not be reached or gave an unusable answer. The message is fit to show the user."""


class LLMProvider(Protocol):
    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        """Send a system and user prompt and return the model's answer as a dict matching `schema`."""
        ...


def parse_json_object(text: str) -> dict:
    """The JSON object a model wrote as its answer. Raises LLMError when it is anything else."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise LLMError("The model's answer was not valid JSON.") from error
    if not isinstance(parsed, dict):
        raise LLMError("The model's answer was not a JSON object.")
    return parsed


def get_card_maker(settings: Settings) -> LLMProvider:
    """The model that makes the cards from the notes. May raise LLMError."""
    url_setting = "CARDS_OLLAMA_URL" if settings.cards_ollama_url else "OLLAMA_URL"
    return _make_provider(settings.card_maker(), settings.anthropic_api_key, url_setting)


def get_answer_checker(settings: Settings) -> LLMProvider:
    """The model that judges what the reader types in a quiz. May raise LLMError."""
    return _make_provider(settings.answer_checker(), settings.anthropic_api_key, "OLLAMA_URL")


def _make_provider(choice: ModelChoice, api_key: str, url_setting: str) -> LLMProvider:
    # Imported here so that using one provider never requires the other's setup.
    if choice.provider == "mock":
        from quiz.llm.mock import MockProvider

        return MockProvider()

    if choice.provider == "anthropic":
        from quiz.llm.anthropic import AnthropicProvider

        return AnthropicProvider(api_key=api_key, model=choice.name)

    from quiz.llm.ollama import OllamaProvider

    return OllamaProvider(base_url=choice.ollama_url, model=choice.name, url_setting=url_setting)
