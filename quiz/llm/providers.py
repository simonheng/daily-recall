"""Makes the two models that the settings ask for: the card maker and the answer checker."""

from quiz.config import ModelChoice, Settings
from quiz.llm.base import LLMProvider, TokenCounter, ignore_tokens


def get_card_maker(settings: Settings, count_tokens: TokenCounter = ignore_tokens) -> LLMProvider:
    """The model that makes the cards from the notes."""
    return _make_provider(settings.card_maker(), settings, count_tokens)


def get_answer_checker(settings: Settings, count_tokens: TokenCounter = ignore_tokens) -> LLMProvider:
    """The model that judges what the reader types in a quiz."""
    return _make_provider(settings.answer_checker(), settings, count_tokens)


def _make_provider(choice: ModelChoice, settings: Settings, count_tokens: TokenCounter) -> LLMProvider:
    # Only the chosen provider is loaded: the package for Claude alone makes the app start slower and take
    # more memory.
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
