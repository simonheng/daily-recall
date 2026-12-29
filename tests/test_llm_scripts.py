"""Tests for scripts/check_llm.py and scripts/eval_generation.py, without a network."""

import sys
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from quiz.config import Settings
from quiz.llm import card_requests
from quiz.llm.answer_prompts import GRADING_SYSTEM_PROMPT
from quiz.llm.anthropic import AnthropicProvider
from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.llm.mock import MockProvider
from quiz.llm.ollama import OllamaProvider

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_llm  # noqa: E402
import eval_generation  # noqa: E402

API_KEY = "secret-key-for-tests"
GOOD_GRADE = '{"verdict": "correct", "feedback": "Well put."}'


def settings_for(llm_provider: str, cards_provider: str = "") -> Settings:
    return Settings(
        _env_file=None,
        llm_provider=llm_provider,
        cards_provider=cards_provider,
        cards_model="",
        cards_ollama_url="",
        anthropic_api_key=API_KEY,
    )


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
    assert check_llm.check_answer_checker(settings_for("ollama"), ollama_with_models(models, model=model))

    output = capsys.readouterr().out
    assert "http://192.168.1.20:11434" in output
    assert "Well put." in output
    assert "ready to use" in output


def test_missing_model_is_named_with_the_command_to_get_it(capsys):
    assert not check_llm.check_answer_checker(settings_for("ollama"), ollama_with_models(["gemma3:4b"]))

    output = capsys.readouterr().out
    assert "Run this on the computer with Ollama: ollama pull qwen3:8b" in output
    assert "gemma3:4b" in output


def test_unreachable_ollama_is_a_problem(capsys):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("asleep")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OllamaProvider("http://192.168.1.20:11434", "qwen3:8b", http_client=client)

    assert not check_llm.check_answer_checker(settings_for("ollama"), provider)
    assert "PROBLEM: Could not reach Ollama at http://192.168.1.20:11434" in capsys.readouterr().out


def test_unusable_grade_is_a_problem(capsys):
    provider = ollama_with_models(["qwen3:8b"], graded='{"verdict": "great"}')

    assert not check_llm.check_answer_checker(settings_for("ollama"), provider)
    assert "PROBLEM" in capsys.readouterr().out


def test_wrong_grade_works_but_gives_a_warning(capsys):
    provider = FakeProvider([{"verdict": "wrong", "feedback": "No."}])

    assert check_llm.check_answer_checker(settings_for("anthropic"), provider)
    assert "too strictly" in capsys.readouterr().out


def test_api_key_is_never_printed(capsys):
    def create(**request):
        raise anthropic.AnthropicError(f"Bad header: {API_KEY}")

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    provider = AnthropicProvider(api_key=API_KEY, model="claude-haiku-5-5", client=client)

    assert not check_llm.check_answer_checker(settings_for("anthropic"), provider)
    output = capsys.readouterr().out
    assert API_KEY not in output
    assert "[API key]" in output


@pytest.mark.parametrize("llm_provider", ["ollama", "anthropic", "mock"])
def test_description_of_the_settings_has_no_api_key(llm_provider):
    assert API_KEY not in check_llm.describe_settings(settings_for(llm_provider))


def test_mock_needs_no_check(capsys):
    assert check_llm.check_answer_checker(settings_for("mock"), MockProvider())
    assert "docs/SETUP-LLM.md" in capsys.readouterr().out


# --- check_llm with one model and with two ---

GRADE = {"verdict": "correct", "feedback": "Well put."}
EXAMPLE_QUOTE = "Harm comes from our own judgement, not from what others do."


def multiple_choice_card() -> dict:
    return {
        "kind": "multiple_choice",
        "question": "Where does harm come from?",
        "answer": "Our own judgement",
        "choices": ["Our own judgement", "Other people", "Bad luck", "The gods"],
        "source_quote": EXAMPLE_QUOTE,
    }


def free_text_card() -> dict:
    return {
        "kind": "free_text",
        "question": "What does harm come from?",
        "answer": "Our own judgement.",
        "source_quote": EXAMPLE_QUOTE,
    }


def run_check(monkeypatch, settings: Settings, card_maker=None, answer_checker=None) -> int:
    """Run the script and return its exit code. A model that is not given comes from the settings."""
    monkeypatch.setattr(check_llm, "get_settings", lambda: settings)
    if card_maker is not None:
        monkeypatch.setattr(check_llm, "get_card_maker", lambda settings: card_maker)
    if answer_checker is not None:
        monkeypatch.setattr(check_llm, "get_answer_checker", lambda settings: answer_checker)
    return check_llm.main()


def test_with_one_model_only_the_test_grade_is_asked(monkeypatch, capsys):
    provider = FakeProvider([GRADE])

    assert run_check(monkeypatch, settings_for("anthropic"), provider, provider) == 0

    assert [call.system for call in provider.calls] == [GRADING_SYSTEM_PROMPT]
    output = capsys.readouterr().out
    assert "Checking the Claude API with the model claude-haiku-5-5." in output
    assert "The LLM is ready to use." in output
    assert "makes the cards" not in output


def test_with_two_models_both_are_checked(monkeypatch, capsys):
    card_maker = FakeProvider([{"cards": [multiple_choice_card()]}])
    answer_checker = FakeProvider([GRADE])

    settings = settings_for("ollama", cards_provider="anthropic")
    assert run_check(monkeypatch, settings, card_maker, answer_checker) == 0

    assert (len(card_maker.calls), len(answer_checker.calls)) == (1, 1)
    output = capsys.readouterr().out
    assert "The model that makes the cards: Claude, with the model claude-haiku-5-5." in output
    assert "OK: it made a card, with this question: Where does harm come from?" in output
    assert "The model that checks your answers: Ollama at http://" in output
    assert "Both models are ready to use." in output
    assert "The LLM is ready to use." not in output


@pytest.mark.parametrize(
    "card_answer, grade_answer",
    [
        (LLMError("The maker is down."), GRADE),
        ({"cards": [multiple_choice_card()]}, LLMError("The checker is down.")),
        (LLMError("The maker is down."), LLMError("The checker is down.")),
    ],
    ids=["card maker fails", "answer checker fails", "both fail"],
)
def test_a_failing_model_does_not_stop_the_check_of_the_other(monkeypatch, capsys, card_answer, grade_answer):
    card_maker, answer_checker = FakeProvider([card_answer]), FakeProvider([grade_answer])

    settings = settings_for("ollama", cards_provider="anthropic")
    assert run_check(monkeypatch, settings, card_maker, answer_checker) == 1

    assert (len(card_maker.calls), len(answer_checker.calls)) == (1, 1)
    output = capsys.readouterr().out
    assert "PROBLEM: " in output
    assert "Not ready yet: see PROBLEM above." in output
    assert "ready to use" not in output


def test_a_card_maker_that_can_not_be_made_is_a_problem(monkeypatch, capsys):
    settings = settings_for("ollama", cards_provider="anthropic").model_copy(update={"anthropic_api_key": ""})
    answer_checker = FakeProvider([GRADE])

    assert run_check(monkeypatch, settings, answer_checker=answer_checker) == 1

    assert len(answer_checker.calls) == 1
    assert "PROBLEM: The key for Claude is not set." in capsys.readouterr().out


def test_an_ollama_card_maker_must_have_its_model(capsys):
    settings = settings_for("anthropic", cards_provider="ollama")

    assert not check_llm.check_card_maker(settings, ollama_with_models(["gemma3:4b"]))

    assert "ollama pull qwen3:8b" in capsys.readouterr().out


def test_no_usable_card_from_the_example_is_only_a_note(capsys):
    settings = settings_for("ollama", cards_provider="anthropic")

    assert check_llm.check_card_maker(settings, FakeProvider([{"cards": []}]))

    output = capsys.readouterr().out
    assert "NOTE: " in output
    assert "PROBLEM" not in output


@pytest.mark.parametrize(
    "responses",
    [
        [{"cards": [multiple_choice_card(), free_text_card()]}],
        [{"cards": [free_text_card(), free_text_card()]}, {"not_asked": "", "answers": True, "good": True}],
    ],
    ids=["a card without a check", "a free-text card and its check"],
)
def test_the_example_card_is_the_first_one_and_nothing_more_is_asked(responses):
    provider = FakeProvider(responses)

    card = check_llm.first_example_card(provider)

    assert card.source_quote == EXAMPLE_QUOTE
    assert len(provider.calls) == len(responses)


def test_the_mock_can_make_a_card_from_the_example():
    """So the example has something to ask about."""
    assert check_llm.first_example_card(MockProvider()) is not None


@pytest.mark.parametrize(
    "llm_provider, cards_provider", [("mock", "ollama"), ("ollama", "mock")], ids=["checker", "maker"]
)
def test_a_mock_in_one_role_is_not_checked(monkeypatch, capsys, llm_provider, cards_provider):
    card_maker = FakeProvider([{"cards": []}])
    answer_checker = FakeProvider([GRADE])

    settings = settings_for(llm_provider, cards_provider)
    assert run_check(monkeypatch, settings, card_maker, answer_checker) == 0

    assert len(card_maker.calls) == (0 if cards_provider == "mock" else 1)
    assert len(answer_checker.calls) == (0 if llm_provider == "mock" else 1)
    output = capsys.readouterr().out
    assert "No LLM, only simple rules to try out the app." in output
    assert "Both models are ready to use." in output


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
    monkeypatch.setattr(eval_generation, "get_card_maker", lambda settings: provider)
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
    monkeypatch.setattr(eval_generation, "get_card_maker", lambda settings: provider)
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
    monkeypatch.setattr(eval_generation, "get_card_maker", lambda settings: provider)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", str(notes)])

    assert eval_generation.main() == 0

    printed = capsys.readouterr().out
    assert "NOT SHORTENED: Kept the whole answer of a card" in printed
    assert "Kept 1 cards, dropped 0 because of a problem." in printed


def test_evaluation_uses_the_card_maker_and_names_it(monkeypatch, capsys, tmp_path, restore_card_logger):
    notes = tmp_path / "notes.md"
    notes.write_text("Things themselves do not touch the soul.", encoding="utf-8")
    settings = Settings(_env_file=None, llm_provider="ollama", cards_provider="mock")
    monkeypatch.setattr(eval_generation, "get_settings", lambda: settings)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", str(notes)])

    assert eval_generation.main() == 0

    assert "Provider: No LLM, only simple rules to try out the app." in capsys.readouterr().out


@pytest.mark.parametrize(
    "changes, problem",
    [
        (
            {"cards_provider": "anthropic", "cards_ollama_url": "http://192.168.1.20:11434"},
            "PROBLEM: CARDS_OLLAMA_URL is set, but Claude makes the cards, so your notes would go to "
            "Anthropic. Set CARDS_PROVIDER=ollama to use that Ollama, or leave CARDS_OLLAMA_URL empty.\n",
        ),
        (
            {"cards_provider": "anthropic", "cards_model": "gemma4:12b"},
            "PROBLEM: CARDS_MODEL is not a Claude model, but Claude makes the cards. "
            "Set CARDS_PROVIDER=ollama for a model of Ollama, or fill in a Claude model.\n",
        ),
        (
            {"cards_provider": "claude"},
            "PROBLEM: CARDS_PROVIDER: Input should be 'ollama', 'anthropic' or 'mock'.\n",
        ),
    ],
    ids=["an address for Claude", "a model that is not Claude's", "an unknown card maker"],
)
def test_settings_that_are_refused_are_told_in_plain_words(monkeypatch, capsys, changes, problem):
    def get_settings() -> Settings:
        return Settings(_env_file=None, llm_provider="ollama", anthropic_api_key=API_KEY, **changes)

    monkeypatch.setattr(check_llm, "get_settings", get_settings)

    assert check_llm.main() == 1

    assert capsys.readouterr().out == problem
