"""App settings, read from environment variables and the .env file."""

import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROVIDERS = ("ollama", "anthropic", "openai", "mock")
# The ones that have search_and_complete_json (see quiz/llm/base.py). The mock only acts as if.
PROVIDERS_THAT_SEARCH = ("anthropic", "mock")


class SettingsError(Exception):
    """The app can't start with these settings. The message is for the user and holds none of the values."""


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

    provider: str
    name: str = ""  # Empty for the mock.
    ollama_url: str = ""  # Only for Ollama, so that equal choices are the same model.

    def description(self) -> str:
        """In words, to show the user. Without a full stop."""
        if self.provider == "ollama":
            return f"Ollama at {self.ollama_url}, with the model {self.name}"
        if self.provider == "anthropic":
            return f"Claude, with the model {self.name}"
        if self.provider == "openai":
            return f"OpenAI, with the model {self.name}"
        return "No LLM, only simple rules to try out the app"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field(default_factory=default_database_url)

    # See docs/SETUP-LLM.md. Nothing is chosen for the user, so what a role needs must be filled in. The
    # provider "mock" makes cards and grades without any LLM, to try the app out.
    card_llm_provider: str = ""
    card_llm_model: str = ""
    answer_llm_provider: str = ""
    answer_llm_model: str = ""
    ollama_url: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""

    @model_validator(mode="after")
    def refuse_incomplete_settings(self) -> Self:
        lines = self._settings_to_fill_in()
        if not lines:
            return self
        # Not a ValueError on purpose: pydantic would put its own text, with the values, around the message.
        raise SettingsError(
            "\n".join(
                [
                    "Daily Recall can't start. These settings are missing or unknown:",
                    *[f"- {line}" for line in lines],
                    "Fill them in where you keep the settings of the app, such as the file .env. "
                    "The file .env.example explains each one.",
                ]
            )
        )

    def answer_checker(self) -> ModelChoice:
        """The model that is asked about everything in a quiz."""
        return self._model_choice(self.answer_llm_provider, self.answer_llm_model)

    def card_maker(self) -> ModelChoice:
        """The model that makes the cards from the notes."""
        return self._model_choice(self.card_llm_provider, self.card_llm_model)

    def uses_two_models(self) -> bool:
        return self.card_maker() != self.answer_checker()

    def can_search_the_web(self) -> bool:
        """Only the card maker is ever asked to search."""
        return self.card_maker().provider in PROVIDERS_THAT_SEARCH

    def _model_choice(self, provider: str, model: str) -> ModelChoice:
        if provider == "mock":
            return ModelChoice(provider)
        if provider == "ollama":
            return ModelChoice(provider, model, self.ollama_url)
        return ModelChoice(provider, model)

    def _settings_to_fill_in(self) -> list[str]:
        """One line for every setting that is missing or unknown, saying what to fill in."""
        roles = [
            ("CARD", self.card_llm_provider, self.card_llm_model, "makes the cards"),
            ("ANSWER", self.answer_llm_provider, self.answer_llm_model, "checks your answers"),
        ]
        lines = []
        for role, provider, model, job in roles:
            if provider not in PROVIDERS:
                lines.append(f"{role}_LLM_PROVIDER: fill in ollama, anthropic, openai or mock")
            if provider != "mock" and not model:
                lines.append(f"{role}_LLM_MODEL: fill in the name of the model that {job}")

        providers_in_use = [self.card_llm_provider, self.answer_llm_provider]
        if "ollama" in providers_in_use and not self.ollama_url:
            lines.append("OLLAMA_URL: fill in the address of Ollama, such as http://192.168.1.20:11434")
        if "anthropic" in providers_in_use and not self.anthropic_api_key:
            lines.append("ANTHROPIC_API_KEY: fill in your API key for Claude")
        if "openai" in providers_in_use and not self.openai_api_key:
            lines.append("OPENAI_API_KEY: fill in your API key for OpenAI")
        return lines


@lru_cache
def get_settings() -> Settings:
    """The settings of this computer. Every program gets them here, so it stops here when they are wrong."""
    try:
        return Settings()
    except SettingsError as error:
        sys.exit(str(error))
