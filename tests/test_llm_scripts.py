"""Tests for scripts/check_llm.py and scripts/eval_generation.py, without a network."""

import sys
from pathlib import Path

import httpx
import pytest

from quiz.config import Settings
from quiz.llm import card_requests
from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.llm.mock import MockProvider
from quiz.llm.ollama import OllamaProvider

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_llm  # noqa: E402
import eval_generation  # noqa: E402

API_KEY = "secret-key-for-tests"
GOOD_GRADE = '{"verdict": "correct", "feedback": "Well put."}'


def settings_for(llm_provider: str) -> Settings:
    return Settings(_env_file=None, llm_provider=llm_provider, anthropic_api_key=API_KEY)


def ollama_with_models(model_names: list[str], graded: str = GOOD_GRADE, model: str = "qwen3:8b"):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": name} for name in model_names]})
        return httpx.Response(200, json={"message": {"content": graded}, "done": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OllamaProvider(base_url="http://192.168.1.20:11434", model=model, http_client=client)


# --- check_llm ---


@pytest.mark.parametrize(
    "models, model", [(["qwen3:8b"], "qwen3:8b"), (["qwen3:8b", "mistral:latest"], "mistral")]
)
def test_working_ollama_is_ready(capsys, models, model):
    assert check_llm.check_llm(settings_for("ollama"), ollama_with_models(models, model=model))

    output = capsys.readouterr().out
    assert "http://192.168.1.20:11434" in output
    assert "Well put." in output
    assert "ready to use" in output


def test_missing_model_is_named_with_the_command_to_get_it(capsys):
    assert not check_llm.check_llm(settings_for("ollama"), ollama_with_models(["gemma3:4b"]))

    output = capsys.readouterr().out
    assert "Run this on the computer with Ollama: ollama pull qwen3:8b" in output
    assert "gemma3:4b" in output


def test_unreachable_ollama_is_a_problem(capsys):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("asleep")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OllamaProvider("http://192.168.1.20:11434", "qwen3:8b", http_client=client)

    assert not check_llm.check_llm(settings_for("ollama"), provider)
    assert "PROBLEM: Could not reach Ollama at http://192.168.1.20:11434" in capsys.readouterr().out


def test_unusable_grade_is_a_problem(capsys):
    provider = ollama_with_models(["qwen3:8b"], graded='{"verdict": "great"}')

    assert not check_llm.check_llm(settings_for("ollama"), provider)
    assert "PROBLEM" in capsys.readouterr().out


def test_wrong_grade_works_but_gives_a_warning(capsys):
    provider = FakeProvider([{"verdict": "wrong", "feedback": "No."}])

    assert check_llm.check_llm(settings_for("anthropic"), provider)
    assert "too strictly" in capsys.readouterr().out


def test_api_key_is_never_printed(capsys):
    provider = FakeProvider([LLMError(f"Bad header: {API_KEY}")])

    assert not check_llm.check_llm(settings_for("anthropic"), provider)
    output = capsys.readouterr().out
    assert API_KEY not in output
    assert "[API key]" in output


@pytest.mark.parametrize("llm_provider", ["ollama", "anthropic", "mock"])
def test_description_of_the_settings_has_no_api_key(llm_provider):
    assert API_KEY not in check_llm.describe_settings(settings_for(llm_provider))


def test_mock_needs_no_check(capsys):
    assert check_llm.check_llm(settings_for("mock"), MockProvider())
    assert "docs/SETUP-LLM.md" in capsys.readouterr().out


# --- eval_generation ---

SAMPLE = eval_generation.SAMPLES_DIR / "meditations.md"
OTHER_SAMPLE = eval_generation.SAMPLES_DIR / "enchiridion.md"


def test_evaluation_prints_cards_of_the_next_special_kind_or_of_all_kinds(capsys):
    kept_with_one_kind = eval_generation.evaluate_file(MockProvider(), SAMPLE, all_kinds=False)
    output = capsys.readouterr().out
    assert "[order_events]" in output and "[match_pairs]" in output
    assert "[defend_view]" not in output

    kept_with_all_kinds = eval_generation.evaluate_file(MockProvider(), SAMPLE, all_kinds=True)
    assert "[defend_view]" in capsys.readouterr().out
    assert kept_with_all_kinds > kept_with_one_kind


def test_evaluation_compares_the_two_samples(capsys):
    assert eval_generation.evaluate_comparison(MockProvider(), SAMPLE, OTHER_SAMPLE) == 1
    assert "other_quote" in capsys.readouterr().out


@pytest.fixture
def restore_card_logger():
    """eval_generation.main() adds a handler to the logger and lowers its level."""
    handlers, level = list(card_requests.logger.handlers), card_requests.logger.level
    yield
    card_requests.logger.handlers = handlers
    card_requests.logger.setLevel(level)


def test_evaluation_counts_a_dropped_card(monkeypatch, capsys, tmp_path, restore_card_logger):
    notes = tmp_path / "notes.md"
    notes.write_text("Things themselves do not touch the soul.", encoding="utf-8")
    card_with_invented_quote = {
        "kind": "free_text",
        "question": "What is the only good?",
        "answer": "Virtue.",
        "source_quote": "Virtue is the only good.",
    }
    provider = FakeProvider([{"cards": [card_with_invented_quote]}, {"cards": []}])
    monkeypatch.setattr(eval_generation, "get_settings", lambda: settings_for("mock"))
    monkeypatch.setattr(eval_generation, "get_provider", lambda settings: provider)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", str(notes)])

    assert eval_generation.main() == 0

    assert "Kept 0 cards, dropped 1 because of a problem." in capsys.readouterr().out


def test_evaluation_shows_a_shortened_answer_without_counting_it_as_dropped(
    monkeypatch, capsys, tmp_path, restore_card_logger
):
    notes = tmp_path / "notes.md"
    notes.write_text("Things themselves do not touch the soul.", encoding="utf-8")
    card = {
        "kind": "free_text",
        "question": "What do things not touch?",
        "answer": "The soul, in any way.",
        "source_quote": "Things themselves do not touch the soul.",
    }
    extra = {"not_asked": "in any way", "answers": True, "good": False}
    provider = FakeProvider([{"cards": [card]}, extra, {"answer": "The soul."}, {"cards": []}])
    monkeypatch.setattr(eval_generation, "get_settings", lambda: settings_for("mock"))
    monkeypatch.setattr(eval_generation, "get_provider", lambda settings: provider)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", str(notes)])

    assert eval_generation.main() == 0

    printed = capsys.readouterr().out
    assert "SHORTENED: Shortened the answer of a card from 'The soul, in any way.' to 'The soul.'" in printed
    assert "Kept 1 cards, dropped 0 because of a problem." in printed


def test_evaluation_sends_each_section_with_the_one_before_it(tmp_path):
    notes = tmp_path / "notes.md"
    first, second = "The oven broke. " * 80, "The mill closed. " * 80
    notes.write_text(f"{first}\n\n{second}", encoding="utf-8")
    provider = FakeProvider([{"cards": []}] * 4)

    eval_generation.evaluate_file(provider, notes, all_kinds=False)

    assert "<before>" not in provider.calls[0].user
    assert f"<before>\n{first.strip()}\n</before>" in provider.calls[2].user


def test_evaluation_shows_an_answer_that_could_not_be_shortened(
    monkeypatch, capsys, tmp_path, restore_card_logger
):
    notes = tmp_path / "notes.md"
    notes.write_text("Things themselves do not touch the soul.", encoding="utf-8")
    card = {
        "kind": "free_text",
        "question": "What do things not touch?",
        "answer": "The soul in any way.",
        "source_quote": "Things themselves do not touch the soul.",
    }
    extra = {"not_asked": "in any way", "answers": True, "good": False}
    provider = FakeProvider([{"cards": [card]}, extra, {"answer": "The soul."}, {"cards": []}])
    monkeypatch.setattr(eval_generation, "get_settings", lambda: settings_for("mock"))
    monkeypatch.setattr(eval_generation, "get_provider", lambda settings: provider)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", str(notes)])

    assert eval_generation.main() == 0

    printed = capsys.readouterr().out
    assert "NOT SHORTENED: Kept the whole answer of a card" in printed
    assert "Kept 1 cards, dropped 0 because of a problem." in printed
