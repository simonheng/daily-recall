"""What quiz/config.py works out from the settings: the database file and the two language models."""

import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from quiz.config import PROVIDERS, ModelChoice, Settings, SettingsError, get_settings
from quiz.llm.base import get_card_maker
from quiz.llm.fake import FakeProvider
from tests.llm_settings import (
    CLAUDE_CHECKS_ANSWERS,
    CLAUDE_FOR_BOTH,
    CLAUDE_MAKES_CARDS,
    MOCK_CHECKS_ANSWERS,
    MOCK_FOR_BOTH,
    MOCK_MAKES_CARDS,
    OPENAI_CHECKS_ANSWERS,
    OPENAI_FOR_BOTH,
    OPENAI_MAKES_CARDS,
    llm_settings,
    remove_llm_variables,
)
from tests.old_databases import BEFORE_TOPICS_TABLES, before_topics_rows

PROJECT_DIR = Path(__file__).resolve().parent.parent
EXAMPLE_ENV_FILE = PROJECT_DIR / ".env.example"


@pytest.fixture
def data_dir(tmp_path, monkeypatch) -> Path:
    """The data folder of a project in which nothing is configured, and which is the working directory."""
    # Importing builds an app, so it happens while DATABASE_URL still points to the in-memory database.
    import quiz.web.app  # noqa: F401

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL")
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


@pytest.mark.parametrize(
    ("existing_files", "used_file"),
    [
        ([], "daily_recall.db"),
        (["book_recall.db"], "book_recall.db"),
        (["book_recall.db", "daily_recall.db"], "daily_recall.db"),
    ],
    ids=["new installation", "only the old file", "both files"],
)
def test_the_default_database_file(data_dir, existing_files, used_file):
    for name in existing_files:
        (data_dir / name).touch()

    assert Settings(_env_file=None).database_url == f"sqlite:///data/{used_file}"


def test_a_database_url_that_is_set_wins(data_dir, monkeypatch):
    (data_dir / "book_recall.db").touch()
    monkeypatch.setenv("DATABASE_URL", "sqlite:///elsewhere.db")

    assert Settings(_env_file=None).database_url == "sqlite:///elsewhere.db"


def test_an_old_database_in_the_default_place_is_found_and_converted(data_dir):
    from quiz.web.app import create_app

    old_file = data_dir / "book_recall.db"
    with closing(sqlite3.connect(old_file)) as connection, connection:
        for statement in BEFORE_TOPICS_TABLES + before_topics_rows(today=date(2026, 12, 6)):
            connection.execute(statement)

    create_app(settings=Settings(_env_file=None), provider=FakeProvider())

    with closing(sqlite3.connect(old_file)) as connection:
        titles = connection.execute("SELECT title FROM topics ORDER BY id").fetchall()
        card_count = connection.execute("SELECT count(*) FROM cards").fetchone()[0]
    assert titles == [("Meditations",), ("The Republic",)]
    assert card_count == 4
    assert not (data_dir / "daily_recall.db").exists()


def test_a_copy_of_the_example_settings_uses_ollama_on_the_same_computer(data_dir, monkeypatch):
    remove_llm_variables(monkeypatch)

    settings = Settings(_env_file=EXAMPLE_ENV_FILE)

    gemma_here = ModelChoice("ollama", "gemma4:12b", "http://localhost:11434")
    assert settings.card_maker() == settings.answer_checker() == gemma_here
    assert settings.anthropic_api_key == settings.openai_api_key == ""
    assert settings.database_url == "sqlite:///data/daily_recall.db"


# --- The card maker and the answer checker --------------------------------------------------------

HOME = "http://ollama.test:11434"
GEMMA_AT_HOME = ModelChoice("ollama", "gemma4:12b", HOME)
QWEN_AT_HOME = ModelChoice("ollama", "qwen3.5:9b", HOME)
HAIKU = ModelChoice("anthropic", "claude-haiku-5-5")
LUNA = ModelChoice("openai", "gpt-6-luna")
MOCK = ModelChoice("mock")


@pytest.mark.parametrize(
    ("changes", "card_maker", "answer_checker"),
    [
        ({}, GEMMA_AT_HOME, GEMMA_AT_HOME),
        ({"card_llm_model": "qwen3.5:9b"}, QWEN_AT_HOME, GEMMA_AT_HOME),
        ({"answer_llm_model": "qwen3.5:9b"}, GEMMA_AT_HOME, QWEN_AT_HOME),
        (CLAUDE_MAKES_CARDS, HAIKU, GEMMA_AT_HOME),
        (CLAUDE_CHECKS_ANSWERS, GEMMA_AT_HOME, HAIKU),
        (CLAUDE_FOR_BOTH, HAIKU, HAIKU),
        (
            CLAUDE_FOR_BOTH | {"card_llm_model": "claude-opus-5-6"},
            ModelChoice("anthropic", "claude-opus-5-6"),
            HAIKU,
        ),
        (MOCK_MAKES_CARDS, MOCK, GEMMA_AT_HOME),
        (MOCK_CHECKS_ANSWERS, GEMMA_AT_HOME, MOCK),
        (OPENAI_MAKES_CARDS, LUNA, GEMMA_AT_HOME),
        (OPENAI_CHECKS_ANSWERS, GEMMA_AT_HOME, LUNA),
        (OPENAI_FOR_BOTH, LUNA, LUNA),
        (CLAUDE_MAKES_CARDS | OPENAI_CHECKS_ANSWERS, HAIKU, LUNA),
    ],
    ids=[
        "one model",
        "another model makes",
        "another model checks",
        "Claude makes",
        "Claude checks",
        "one Claude",
        "two Claudes",
        "mock makes",
        "mock checks",
        "OpenAI makes",
        "OpenAI checks",
        "one OpenAI model",
        "Claude makes and OpenAI checks",
    ],
)
def test_each_role_gets_its_own_provider_and_model(changes, card_maker, answer_checker):
    settings = llm_settings(**changes)

    assert settings.card_maker() == card_maker
    assert settings.answer_checker() == answer_checker
    assert settings.uses_two_models() == (card_maker != answer_checker)


def test_the_mock_needs_no_model_address_or_key():
    settings = llm_settings(
        **MOCK_FOR_BOTH,
        card_llm_model="",
        answer_llm_model="",
        ollama_url="",
        anthropic_api_key="",
        openai_api_key="",
    )

    assert settings.card_maker() == settings.answer_checker() == MOCK


def test_two_mocks_with_other_model_names_are_one_model():
    settings = llm_settings(**MOCK_FOR_BOTH, card_llm_model="qwen3.5:9b")

    assert not settings.uses_two_models()


@pytest.mark.parametrize(
    ("changes", "can_search"),
    [
        (CLAUDE_MAKES_CARDS, True),
        (MOCK_MAKES_CARDS, True),
        ({}, False),
        (OPENAI_MAKES_CARDS, False),
        (CLAUDE_CHECKS_ANSWERS, False),
        (MOCK_CHECKS_ANSWERS, False),
    ],
    ids=["Claude", "mock", "Ollama", "OpenAI", "only Claude checks", "only the mock checks"],
)
def test_only_a_card_maker_that_can_search_the_web_counts(changes, can_search):
    assert llm_settings(**changes).can_search_the_web() == can_search


@pytest.mark.parametrize("provider", PROVIDERS)
def test_the_providers_that_search_are_the_ones_with_the_method(provider):
    settings = llm_settings(card_llm_provider=provider, card_llm_model="some-model")

    has_the_method = hasattr(get_card_maker(settings), "search_and_complete_json")

    assert settings.can_search_the_web() == has_the_method


# --- What is missing --------------------------------------------------------------------------------

NOTHING_FILLED_IN = "\n".join(
    [
        "Daily Recall can't start. These settings are missing or unknown:",
        "- CARD_LLM_PROVIDER: fill in ollama, anthropic, openai or mock",
        "- CARD_LLM_MODEL: fill in the name of the model that makes the cards",
        "- ANSWER_LLM_PROVIDER: fill in ollama, anthropic, openai or mock",
        "- ANSWER_LLM_MODEL: fill in the name of the model that checks your answers",
        "Fill them in where you keep the settings of the app, such as the file .env. "
        "The file .env.example explains each one.",
    ]
)
EVERY_SETTING_EMPTY = dict.fromkeys(
    [
        "card_llm_provider",
        "card_llm_model",
        "answer_llm_provider",
        "answer_llm_model",
        "ollama_url",
        "anthropic_api_key",
        "openai_api_key",
    ],
    "",
)


def refusal_of(**changes: str) -> str:
    with pytest.raises(SettingsError) as refusal:
        llm_settings(**changes)
    return str(refusal.value)


def named_settings(message: str) -> list[str]:
    return re.findall(r"^- (\w+):", message, re.MULTILINE)


def test_nothing_filled_in_asks_for_the_providers_and_models(monkeypatch):
    remove_llm_variables(monkeypatch)

    with pytest.raises(SettingsError) as refusal:
        Settings(_env_file=None)

    assert str(refusal.value) == NOTHING_FILLED_IN


def test_an_empty_setting_is_the_same_as_a_missing_one():
    assert refusal_of(**EVERY_SETTING_EMPTY) == NOTHING_FILLED_IN


@pytest.mark.parametrize(
    ("changes", "missing"),
    [
        ({"card_llm_provider": ""}, ["CARD_LLM_PROVIDER"]),
        ({"answer_llm_provider": ""}, ["ANSWER_LLM_PROVIDER"]),
        ({"card_llm_model": ""}, ["CARD_LLM_MODEL"]),
        ({"answer_llm_model": ""}, ["ANSWER_LLM_MODEL"]),
        (MOCK_CHECKS_ANSWERS | {"ollama_url": ""}, ["OLLAMA_URL"]),
        (MOCK_MAKES_CARDS | {"ollama_url": ""}, ["OLLAMA_URL"]),
        (CLAUDE_MAKES_CARDS | {"anthropic_api_key": ""}, ["ANTHROPIC_API_KEY"]),
        (CLAUDE_CHECKS_ANSWERS | {"anthropic_api_key": ""}, ["ANTHROPIC_API_KEY"]),
        (OPENAI_MAKES_CARDS | {"openai_api_key": ""}, ["OPENAI_API_KEY"]),
        (OPENAI_CHECKS_ANSWERS | {"openai_api_key": ""}, ["OPENAI_API_KEY"]),
        ({"card_llm_model": "", "ollama_url": ""}, ["CARD_LLM_MODEL", "OLLAMA_URL"]),
    ],
    ids=[
        "card provider",
        "answer provider",
        "card model",
        "answer model",
        "address for the cards",
        "address for the answers",
        "key for the cards",
        "key for the answers",
        "OpenAI key for the cards",
        "OpenAI key for the answers",
        "two things",
    ],
)
def test_what_is_missing_is_named(changes, missing):
    assert named_settings(refusal_of(**changes)) == missing


def test_a_missing_address_and_keys_are_told_with_what_to_fill_in():
    claude_and_openai = CLAUDE_MAKES_CARDS | OPENAI_CHECKS_ANSWERS
    both_keys = refusal_of(**claude_and_openai, anthropic_api_key="", openai_api_key="")
    address = refusal_of(ollama_url="")

    assert address.splitlines()[1:-1] == [
        "- OLLAMA_URL: fill in the address of Ollama, such as http://192.168.1.20:11434"
    ]
    assert both_keys.splitlines()[1:-1] == [
        "- ANTHROPIC_API_KEY: fill in your API key for Claude",
        "- OPENAI_API_KEY: fill in your API key for OpenAI",
    ]


@pytest.mark.parametrize(
    "changes",
    [
        {"anthropic_api_key": ""},
        {"openai_api_key": ""},
        CLAUDE_FOR_BOTH | {"ollama_url": "", "openai_api_key": ""},
        OPENAI_FOR_BOTH | {"ollama_url": "", "anthropic_api_key": ""},
    ],
    ids=["no key without Claude", "no key without OpenAI", "only Claude", "only OpenAI"],
)
def test_an_address_or_key_that_no_role_uses_may_be_missing(changes):
    assert not llm_settings(**changes).uses_two_models()


@pytest.mark.parametrize("role", ["card", "answer"])
def test_an_unknown_provider_is_told_without_showing_any_value(role):
    changes = {f"{role}_llm_provider": "claude"}

    message = refusal_of(**changes, anthropic_api_key="sk-secret-key")

    line = f"- {role.upper()}_LLM_PROVIDER: fill in ollama, anthropic, openai or mock"
    assert message.splitlines()[1:-1] == [line]
    assert "claude" not in message
    assert "sk-secret-key" not in message


def test_the_programs_stop_with_the_message_when_settings_are_missing(tmp_path, monkeypatch):
    remove_llm_variables(monkeypatch)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as stop:
        get_settings.__wrapped__()  # Without the cache, which another test may have filled.

    assert stop.value.code == NOTHING_FILLED_IN


def test_the_app_without_settings_prints_only_the_message(tmp_path):
    environment = {"PATH": os.environ["PATH"], "PYTHONPATH": str(PROJECT_DIR)}

    result = subprocess.run(
        [sys.executable, "-c", "import quiz.web.app"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert result.stderr == f"{NOTHING_FILLED_IN}\n"
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "data").exists()
