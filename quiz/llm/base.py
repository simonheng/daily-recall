"""The interface every LLM provider implements, and the factory that picks one from the settings."""

from typing import Protocol

from quiz.config import Settings


class LLMError(Exception):
    """The LLM could not be reached or gave an unusable answer. The message is fit to show the user."""


class LLMProvider(Protocol):
    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        """Send a system and user prompt and return the model's answer as a dict matching `schema`."""
        ...


def get_provider(settings: Settings) -> LLMProvider:
    # Imported here so that using one provider never requires the other's setup.
    if settings.llm_provider == "mock":
        from quiz.llm.mock import MockProvider

        return MockProvider()

    if settings.llm_provider == "anthropic":
        from quiz.llm.anthropic import AnthropicProvider

        return AnthropicProvider(api_key=settings.anthropic_api_key, model=settings.anthropic_model)

    from quiz.llm.ollama import OllamaProvider

    return OllamaProvider(base_url=settings.ollama_url, model=settings.ollama_model)
