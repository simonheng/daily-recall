"""What quiz/config.py works out from the settings: the database file and the two language models."""

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from quiz.config import ModelChoice, Settings
from quiz.llm.fake import FakeProvider
from tests.old_databases import BEFORE_TOPICS_TABLES, before_topics_rows

EXAMPLE_ENV_FILE = Path(__file__).resolve().parent.parent / ".env.example"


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
    for variable in ["LLM_PROVIDER", "OLLAMA_URL"]:
        monkeypatch.delenv(variable, raising=False)

    settings = Settings(_env_file=EXAMPLE_ENV_FILE)

    assert settings.llm_provider == "ollama"
    assert settings.ollama_url == "http://localhost:11434"
    assert settings.database_url == "sqlite:///data/daily_recall.db"
    assert not settings.uses_two_models()


# --- The card maker and the answer checker --------------------------------------------------------

HOME = "http://192.168.1.20:11434"
GEMMA_AT_HOME = ModelChoice("ollama", "gemma4:12b", HOME)
HAIKU = ModelChoice("anthropic", "claude-haiku-5-5")


def settings_with(**changes: str) -> Settings:
    """Ollama at home, with nothing set for the card maker. Everything is given, so that no environment
    variable counts.
    """
    values = {
        "llm_provider": "ollama",
        "ollama_url": HOME,
        "ollama_model": "gemma4:12b",
        "anthropic_api_key": "",
        "anthropic_model": "claude-haiku-5-5",
        "cards_provider": "",
        "cards_model": "",
        "cards_ollama_url": "",
    }
    return Settings(_env_file=None, **values | changes)


@pytest.mark.parametrize(
    ("added", "card_maker"),
    [
        ({}, GEMMA_AT_HOME),
        ({"anthropic_api_key": "a-key"}, GEMMA_AT_HOME),
        ({"cards_model": "qwen3.5:9b"}, ModelChoice("ollama", "qwen3.5:9b", HOME)),
        (
            {"cards_ollama_url": "http://other.test:11434"},
            ModelChoice("ollama", "gemma4:12b", "http://other.test:11434"),
        ),
        ({"cards_provider": "anthropic", "anthropic_api_key": "a-key"}, HAIKU),
        ({"cards_provider": "anthropic"}, HAIKU),
        ({"cards_model": "claude-opus-5-6"}, ModelChoice("ollama", "claude-opus-5-6", HOME)),
        (
            {"cards_provider": "anthropic", "cards_model": "claude-opus-5-6"},
            ModelChoice("anthropic", "claude-opus-5-6"),
        ),
        ({"cards_provider": "mock", "cards_model": "qwen3.5:9b"}, ModelChoice("mock")),
    ],
    ids=[
        "nothing",
        "only a key",
        "only a model",
        "only an address",
        "Claude",
        "Claude without a key",
        "only a Claude model",
        "Claude with a model",
        "mock",
    ],
)
def test_what_is_left_out_for_the_card_maker_comes_from_the_answer_checker(added, card_maker):
    settings = settings_with(**added)

    assert settings.card_maker() == card_maker
    assert settings.answer_checker() == GEMMA_AT_HOME
    assert settings.uses_two_models() == (card_maker != GEMMA_AT_HOME)


def test_an_ollama_card_maker_next_to_claude_takes_the_ollama_settings():
    settings = settings_with(llm_provider="anthropic", cards_provider="ollama")

    assert settings.card_maker() == GEMMA_AT_HOME
    assert settings.answer_checker() == HAIKU


def test_the_mock_with_a_model_for_the_cards_is_still_the_plain_mock():
    settings = settings_with(llm_provider="mock", cards_model="qwen3.5:9b")

    assert settings.card_maker() == ModelChoice("mock")
    assert not settings.uses_two_models()


def test_an_unknown_card_maker_is_refused_by_name():
    with pytest.raises(ValidationError, match="cards_provider"):
        settings_with(cards_provider="claude")


def test_empty_settings_for_the_card_maker_in_a_file_count_as_left_out(data_dir, monkeypatch):
    for variable in ["LLM_PROVIDER", "CARDS_PROVIDER", "CARDS_MODEL", "CARDS_OLLAMA_URL"]:
        monkeypatch.delenv(variable, raising=False)
    env_file = data_dir.parent / ".env"
    env_file.write_text("CARDS_PROVIDER=\nCARDS_MODEL=\nCARDS_OLLAMA_URL=\n")

    assert not Settings(_env_file=env_file).uses_two_models()


def test_an_empty_variable_switches_off_the_card_maker_of_the_file(data_dir, monkeypatch):
    """This is how a demo next to a real .env never uses a paid model."""
    env_file = data_dir.parent / ".env"
    env_file.write_text("CARDS_PROVIDER=anthropic\n")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("CARDS_PROVIDER", "")

    assert Settings(_env_file=env_file).card_maker() == ModelChoice("mock")


OTHER_HOME = "http://other.test:11434"


@pytest.mark.parametrize(
    "changes",
    [
        {"llm_provider": "anthropic", "cards_ollama_url": OTHER_HOME},
        {"cards_provider": "anthropic", "cards_ollama_url": OTHER_HOME},
    ],
    ids=["Claude does both", "Claude only makes the cards"],
)
def test_an_ollama_address_for_cards_that_claude_would_make_is_refused(changes):
    """The notes would go to Anthropic, although the address says that they stay at home."""
    with pytest.raises(ValidationError) as refusal:
        settings_with(anthropic_api_key="sk-secret-key", **changes)

    message = str(refusal.value)
    assert "CARDS_OLLAMA_URL is set, but Claude makes the cards" in message
    assert "Set CARDS_PROVIDER=ollama to use that Ollama, or leave CARDS_OLLAMA_URL empty." in message
    assert "sk-secret-key" not in message
    assert "input_value" not in message


@pytest.mark.parametrize(
    "changes",
    [
        {"llm_provider": "mock"},
        {"llm_provider": "anthropic", "cards_provider": "mock"},
        {"llm_provider": "anthropic", "cards_provider": "ollama"},
    ],
    ids=["demo", "mock makes the cards", "Ollama makes the cards"],
)
def test_an_ollama_address_is_no_problem_without_claude_as_card_maker(changes):
    assert settings_with(cards_ollama_url=OTHER_HOME, **changes).card_maker().provider != "anthropic"


@pytest.mark.parametrize(
    "changes",
    [
        {"llm_provider": "anthropic", "cards_model": "gemma4:12b"},
        {"cards_provider": "anthropic", "cards_model": "gemma4:12b"},
    ],
    ids=["Claude does both", "Claude only makes the cards"],
)
def test_a_model_for_the_cards_that_is_not_claudes_is_refused_while_claude_makes_them(changes):
    """Claude would get the notes first, and only then answer that it does not know the model."""
    with pytest.raises(ValidationError) as refusal:
        settings_with(anthropic_api_key="sk-secret-key", **changes)

    message = str(refusal.value)
    assert "CARDS_MODEL is not a Claude model, but Claude makes the cards." in message
    assert "Set CARDS_PROVIDER=ollama for a model of Ollama, or fill in a Claude model." in message
    for value in ["sk-secret-key", "gemma4:12b", HOME, "input_value"]:
        assert value not in message


@pytest.mark.parametrize(
    "changes",
    [
        {"llm_provider": "mock"},
        {"llm_provider": "anthropic", "cards_provider": "mock"},
        {"llm_provider": "anthropic", "cards_provider": "ollama"},
    ],
    ids=["demo", "mock makes the cards", "Ollama makes the cards"],
)
def test_any_model_name_is_fine_without_claude_as_card_maker(changes):
    assert settings_with(cards_model="gemma4:12b", **changes).card_maker().provider != "anthropic"


@pytest.mark.parametrize("setting", ["llm_provider", "cards_provider"])
def test_a_refused_setting_does_not_show_the_api_key(setting):
    with pytest.raises(ValidationError) as refusal:
        settings_with(anthropic_api_key="sk-secret-key", **{setting: "claude"})

    assert setting in str(refusal.value)
    assert "sk-secret-key" not in str(refusal.value)
    # Pydantic cuts long input short, so the key alone being absent would not prove that none is shown.
    assert "input_value" not in str(refusal.value)
