"""App settings, read from environment variables and the .env file."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["ollama", "anthropic", "mock"]


def default_database_url() -> str:
    """data/daily_recall.db, or the file from when the app was called Book Recall if only that is there."""
    database_file = Path("data/daily_recall.db")
    old_file = Path("data/book_recall.db")
    if old_file.exists() and not database_file.exists():
        database_file = old_file
    return f"sqlite:///{database_file}"


@dataclass(frozen=True)
class ModelChoice:
    """The language model for one of the two roles: the card maker or the answer checker."""

    provider: ProviderName
    name: str = ""  # Empty for the mock.
    ollama_url: str = ""  # Only for Ollama, so that equal choices are the same model.

    def description(self) -> str:
        """In words, to show the user. Without a full stop."""
        if self.provider == "ollama":
            return f"Ollama at {self.ollama_url}, with the model {self.name}"
        if self.provider == "anthropic":
            return f"Claude, with the model {self.name}"
        return "No LLM, only simple rules to try out the app"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        # A refused setting is shown and logged, and what was entered can hold the API key.
        hide_input_in_errors=True,
    )

    database_url: str = Field(default_factory=default_database_url)

    # See docs/SETUP-LLM.md. "mock" makes cards and grades without any LLM, to try the app out.
    llm_provider: ProviderName = "ollama"
    # Can also be another computer in the home network, such as http://192.168.1.20:11434.
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "gemma4:12b"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"
    # Only when another model makes the cards than checks the answers. What is empty comes from above.
    cards_provider: ProviderName | Literal[""] = ""
    cards_model: str = ""
    cards_ollama_url: str = ""

    @model_validator(mode="after")
    def refuse_ollama_settings_for_claude(self) -> Self:
        """A setting meant for Ollama must not end with the notes going to Anthropic."""
        if self.card_maker().provider != "anthropic":
            return self
        if self.cards_ollama_url:
            raise ValueError(
                "CARDS_OLLAMA_URL is set, but Claude makes the cards, so your notes would go to Anthropic. "
                "Set CARDS_PROVIDER=ollama to use that Ollama, or leave CARDS_OLLAMA_URL empty."
            )
        # A model name of Claude always starts with "claude". A wrong name would only show after the notes
        # were sent.
        if self.cards_model and not self.cards_model.startswith("claude"):
            raise ValueError(
                "CARDS_MODEL is not a Claude model, but Claude makes the cards. "
                "Set CARDS_PROVIDER=ollama for a model of Ollama, or fill in a Claude model."
            )
        return self

    def answer_checker(self) -> ModelChoice:
        """The model that is asked about everything in a quiz."""
        return self._model_choice(self.llm_provider)

    def card_maker(self) -> ModelChoice:
        """The model that makes the cards from the notes."""
        provider = self.cards_provider or self.llm_provider
        return self._model_choice(provider, self.cards_model, self.cards_ollama_url)

    def uses_two_models(self) -> bool:
        return self.card_maker() != self.answer_checker()

    def _model_choice(self, provider: ProviderName, model: str = "", ollama_url: str = "") -> ModelChoice:
        if provider == "ollama":
            return ModelChoice(provider, model or self.ollama_model, ollama_url or self.ollama_url)
        if provider == "anthropic":
            return ModelChoice(provider, model or self.anthropic_model)
        return ModelChoice(provider)


@lru_cache
def get_settings() -> Settings:
    return Settings()
