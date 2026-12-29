"""Settings for the tests: Ollama for both roles, unless changed.

Everything is given, so that no environment variable or .env of the developer counts.
"""

import pytest

from quiz.config import Settings

CLAUDE_MAKES_CARDS = {"card_llm_provider": "anthropic", "card_llm_model": "claude-haiku-5-5"}
CLAUDE_CHECKS_ANSWERS = {"answer_llm_provider": "anthropic", "answer_llm_model": "claude-haiku-5-5"}
CLAUDE_FOR_BOTH = CLAUDE_MAKES_CARDS | CLAUDE_CHECKS_ANSWERS
OPENAI_MAKES_CARDS = {"card_llm_provider": "openai", "card_llm_model": "gpt-6-luna"}
OPENAI_CHECKS_ANSWERS = {"answer_llm_provider": "openai", "answer_llm_model": "gpt-6-luna"}
OPENAI_FOR_BOTH = OPENAI_MAKES_CARDS | OPENAI_CHECKS_ANSWERS
MOCK_MAKES_CARDS = {"card_llm_provider": "mock"}
MOCK_CHECKS_ANSWERS = {"answer_llm_provider": "mock"}
MOCK_FOR_BOTH = MOCK_MAKES_CARDS | MOCK_CHECKS_ANSWERS


def llm_settings(**changes: str) -> Settings:
    values = {
        "database_url": "sqlite://",
        "card_llm_provider": "ollama",
        "card_llm_model": "gemma4:12b",
        "answer_llm_provider": "ollama",
        "answer_llm_model": "gemma4:12b",
        "ollama_url": "http://ollama.test:11434",
        "anthropic_api_key": "secret-key",
        "openai_api_key": "openai-secret-key",
    }
    return Settings(_env_file=None, **values | changes)


def remove_llm_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """For tests of what a file or nothing at all gives: environment variables would win over it."""
    for name in Settings.model_fields:
        if name != "database_url":
            monkeypatch.delenv(name.upper(), raising=False)
