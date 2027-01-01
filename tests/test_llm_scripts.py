"""Tests for scripts/check_llm.py and scripts/eval_generation.py, without a network."""

import sys
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from quiz import timeline
from quiz.config import Settings
from quiz.llm import card_requests, fairness
from quiz.llm import timeline as llm_timeline
from quiz.llm.answer_prompts import GRADING_SYSTEM_PROMPT
from quiz.llm.anthropic import AnthropicProvider
from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.llm.mock import MockProvider
from quiz.llm.ollama import OllamaProvider
from tests.llm_settings import (
    CLAUDE_CHECKS_ANSWERS,
    CLAUDE_FOR_BOTH,
    CLAUDE_MAKES_CARDS,
    MOCK_CHECKS_ANSWERS,
    MOCK_FOR_BOTH,
    MOCK_MAKES_CARDS,
    llm_settings,
)
from tests.raw_cards import (
    GOOD_ANSWER,
    NO_OTHER_ANSWERS,
    importance_answer,
    other_answers_response,
    rewrite_response,
    ruler,
    search_result,
    things,
    undated_ruler,
    years_found,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_llm  # noqa: E402
import eval_generation  # noqa: E402

API_KEY = "secret-key-for-tests"
GOOD_GRADE = '{"verdict": "correct", "feedback": "Well put."}'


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
    assert check_llm.check_answer_checker(llm_settings(), ollama_with_models(models, model=model))

    output = capsys.readouterr().out
    assert "http://192.168.1.20:11434" in output
    assert "Well put." in output
    assert "ready to use" in output


def test_missing_model_is_named_with_the_command_to_get_it(capsys):
    assert not check_llm.check_answer_checker(llm_settings(), ollama_with_models(["gemma3:4b"]))

    output = capsys.readouterr().out
    assert "Run this on the computer with Ollama: ollama pull qwen3:8b" in output
    assert "gemma3:4b" in output


def test_unreachable_ollama_is_a_problem(capsys):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("asleep")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OllamaProvider("http://192.168.1.20:11434", "qwen3:8b", http_client=client)

    assert not check_llm.check_answer_checker(llm_settings(), provider)
    assert "PROBLEM: Could not reach Ollama at http://192.168.1.20:11434" in capsys.readouterr().out


def test_unusable_grade_is_a_problem(capsys):
    provider = ollama_with_models(["qwen3:8b"], graded='{"verdict": "great"}')

    assert not check_llm.check_answer_checker(llm_settings(), provider)
    assert "PROBLEM" in capsys.readouterr().out


def test_wrong_grade_works_but_gives_a_warning(capsys):
    provider = FakeProvider([{"verdict": "wrong", "feedback": "No."}])

    assert check_llm.check_answer_checker(llm_settings(**CLAUDE_FOR_BOTH), provider)
    assert "too strictly" in capsys.readouterr().out


def test_api_key_is_never_printed(capsys):
    def create(**request):
        raise anthropic.AnthropicError(f"Bad header: {API_KEY}")

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    provider = AnthropicProvider(api_key=API_KEY, model="claude-haiku-5-5", client=client)

    settings = llm_settings(**CLAUDE_FOR_BOTH, anthropic_api_key=API_KEY)

    assert not check_llm.check_answer_checker(settings, provider)
    output = capsys.readouterr().out
    assert API_KEY not in output
    assert "[API key]" in output


def test_mock_needs_no_check(capsys):
    assert check_llm.check_answer_checker(llm_settings(**MOCK_FOR_BOTH), MockProvider())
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
    settings = llm_settings(**CLAUDE_FOR_BOTH, anthropic_api_key=API_KEY)

    assert run_check(monkeypatch, settings, provider, provider) == 0

    assert [call.system for call in provider.calls] == [GRADING_SYSTEM_PROMPT]
    output = capsys.readouterr().out
    role_line = "The model that makes the cards and checks your answers: "
    assert output.startswith(f"{role_line}Claude, with the model claude-haiku-5-5.\n")
    assert "The LLM is ready to use." in output
    assert API_KEY not in output


def test_with_two_models_both_are_checked(monkeypatch, capsys):
    card_maker = FakeProvider([{"cards": [multiple_choice_card()]}])
    answer_checker = FakeProvider([GRADE])

    settings = llm_settings(**CLAUDE_MAKES_CARDS)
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

    settings = llm_settings(**CLAUDE_MAKES_CARDS)
    assert run_check(monkeypatch, settings, card_maker, answer_checker) == 1

    assert (len(card_maker.calls), len(answer_checker.calls)) == (1, 1)
    output = capsys.readouterr().out
    assert "PROBLEM: " in output
    assert "Not ready yet: see PROBLEM above." in output
    assert "ready to use" not in output


def test_an_ollama_card_maker_must_have_its_model(capsys):
    settings = llm_settings(**CLAUDE_CHECKS_ANSWERS)

    assert not check_llm.check_card_maker(settings, ollama_with_models(["gemma3:4b"]))

    assert "ollama pull qwen3:8b" in capsys.readouterr().out


def test_no_usable_card_from_the_example_is_only_a_note(capsys):
    settings = llm_settings(**CLAUDE_MAKES_CARDS)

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
    "changes, asked",
    [(MOCK_CHECKS_ANSWERS, (1, 0)), (MOCK_MAKES_CARDS, (0, 1))],
    ids=["mock checks", "mock makes"],
)
def test_a_mock_in_one_role_is_not_checked(monkeypatch, capsys, changes, asked):
    card_maker = FakeProvider([{"cards": []}])
    answer_checker = FakeProvider([GRADE])

    assert run_check(monkeypatch, llm_settings(**changes), card_maker, answer_checker) == 0

    assert (len(card_maker.calls), len(answer_checker.calls)) == asked
    output = capsys.readouterr().out
    assert "No LLM, only simple rules to try out the app." in output
    assert "Both models are ready to use." in output


def test_a_mock_in_both_roles_has_nothing_to_check(monkeypatch, capsys):
    assert run_check(monkeypatch, llm_settings(**MOCK_FOR_BOTH)) == 0

    assert capsys.readouterr().out == (
        "The model that makes the cards and checks your answers: "
        "No LLM, only simple rules to try out the app.\n"
        "Both roles use mock, so the app uses no LLM at all. To use one, see docs/SETUP-LLM.md.\n"
    )


# --- eval_generation ---

SAMPLE = eval_generation.SAMPLES_DIR / "meditations.md"
OTHER_SAMPLE = eval_generation.SAMPLES_DIR / "enchiridion.md"


def test_evaluation_prints_cards_of_the_next_special_kind_or_of_all_kinds(capsys):
    kept_with_one_kind = eval_generation.evaluate_file(
        MockProvider(), MockProvider(), SAMPLE, all_kinds=False
    )
    output = capsys.readouterr().out
    assert "[order_events]" in output and "[match_pairs]" in output
    assert "[defend_view]" not in output

    kept_with_all_kinds = eval_generation.evaluate_file(
        MockProvider(), MockProvider(), SAMPLE, all_kinds=True
    )
    assert "[defend_view]" in capsys.readouterr().out
    assert kept_with_all_kinds > kept_with_one_kind


def test_evaluation_compares_the_two_samples(capsys):
    assert eval_generation.evaluate_comparison(MockProvider(), SAMPLE, OTHER_SAMPLE) == 1
    assert "other_quote" in capsys.readouterr().out


@pytest.fixture
def restore_loggers():
    """eval_generation.main() adds a handler to these loggers and lowers their level."""
    loggers = [card_requests.logger, fairness.logger, llm_timeline.logger, timeline.logger]
    before = [(logger, list(logger.handlers), logger.level) for logger in loggers]
    yield
    for logger, handlers, level in before:
        logger.handlers = handlers
        logger.setLevel(level)


def test_evaluation_counts_a_dropped_card(monkeypatch, capsys, tmp_path, restore_loggers):
    notes = tmp_path / "notes.md"
    notes.write_text("Things themselves do not touch the soul.", encoding="utf-8")
    card_with_invented_quote = {
        "kind": "free_text",
        "question": "What is the only good?",
        "answer": "Virtue.",
        "source_quote": "Virtue is the only good.",
    }
    provider = FakeProvider([{"cards": [card_with_invented_quote]}, {"cards": []}])
    monkeypatch.setattr(eval_generation, "get_settings", lambda: llm_settings(**MOCK_FOR_BOTH))
    monkeypatch.setattr(eval_generation, "get_card_maker", lambda settings: provider)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", str(notes)])

    assert eval_generation.main() == 0

    assert "Kept 0 cards, dropped 1 because of a problem." in capsys.readouterr().out


def test_evaluation_shows_a_shortened_answer_without_counting_it_as_dropped(
    monkeypatch, capsys, tmp_path, restore_loggers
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
    provider = FakeProvider(
        [
            {"cards": [card]},
            extra,
            {"answer": "The soul."},
            importance_answer("2"),
            NO_OTHER_ANSWERS,
            {"cards": []},
        ]
    )
    monkeypatch.setattr(eval_generation, "get_settings", lambda: llm_settings(**MOCK_FOR_BOTH))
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

    eval_generation.evaluate_file(provider, FakeProvider(), notes, all_kinds=False)

    assert "<before>" not in provider.calls[0].user
    assert f"<before>\n{first.strip()}\n</before>" in provider.calls[2].user


def test_evaluation_shows_an_answer_that_could_not_be_shortened(
    monkeypatch, capsys, tmp_path, restore_loggers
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
    provider = FakeProvider(
        [
            {"cards": [card]},
            extra,
            {"answer": "The soul."},
            importance_answer("2"),
            NO_OTHER_ANSWERS,
            {"cards": []},
        ]
    )
    monkeypatch.setattr(eval_generation, "get_settings", lambda: llm_settings(**MOCK_FOR_BOTH))
    monkeypatch.setattr(eval_generation, "get_card_maker", lambda settings: provider)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", str(notes)])

    assert eval_generation.main() == 0

    printed = capsys.readouterr().out
    assert "NOT SHORTENED: Kept the whole answer of a card" in printed
    assert "Kept 1 cards, dropped 0 because of a problem." in printed


def test_evaluation_uses_the_card_maker_and_names_it(monkeypatch, capsys, tmp_path, restore_loggers):
    notes = tmp_path / "notes.md"
    notes.write_text("Things themselves do not touch the soul.", encoding="utf-8")
    settings = llm_settings(**MOCK_MAKES_CARDS)
    monkeypatch.setattr(eval_generation, "get_settings", lambda: settings)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", str(notes)])

    assert eval_generation.main() == 0

    printed = capsys.readouterr().out
    assert "Provider: No LLM, only simple rules to try out the app." in printed
    assert f"Answer checker: {settings.answer_checker().description()}." in printed


def test_evaluation_prints_the_cards_that_would_be_left_out(capsys):
    eval_generation.evaluate_file(MockProvider(), MockProvider(), SAMPLE, all_kinds=False)

    left_out = [line for line in capsys.readouterr().out.splitlines() if "LEFT OUT: " in line]
    sections = eval_generation.read_sections(SAMPLE)
    assert len(left_out) == len(sections)
    assert left_out[0].startswith("  LEFT OUT: ")
    assert left_out[0].endswith("(Mock rating (no LLM).)")


def test_evaluation_goes_on_when_a_section_could_not_be_rated(capsys, tmp_path):
    notes = tmp_path / "notes.md"
    first = f"{EXAMPLE_QUOTE} " + "The oven broke. " * 80
    second = f"{EXAMPLE_QUOTE} " + "The mill closed. " * 80
    notes.write_text(f"{first}\n\n{second}", encoding="utf-8")
    nothing = {"cards": []}
    cards = {"cards": [multiple_choice_card()]}
    provider = FakeProvider(
        [cards, LLMError("Ollama timed out"), nothing, cards, importance_answer("1"), nothing]
    )

    assert eval_generation.evaluate_file(provider, FakeProvider(), notes, all_kinds=False) == 2

    printed = capsys.readouterr().out
    assert "  NOT RATED: Ollama timed out" in printed
    assert "  LEFT OUT: Where does harm come from? (A reason.)" in printed
    assert len(provider.calls) == 6


TYPED_CARD = {
    "kind": "free_text",
    "question": "What does harm come from?",
    "answer": "Our own judgement.",
    "source_quote": EXAMPLE_QUOTE,
}
REWRITE = rewrite_response("What does harm come from, as judged by us?", "Our judgement.", EXAMPLE_QUOTE)
SUSPECTED = [
    "  SUSPECTED: What does harm come from?",
    "      answer:",
    "        Our own judgement.",
    "      other answer:",
    "        Other people.",
]


def evaluate_typed_card(monkeypatch, capsys, tmp_path, card_maker: list, grades: list) -> list[str]:
    """Run the script on notes with one typed card and return the printed lines."""
    notes = tmp_path / "notes.md"
    notes.write_text(EXAMPLE_QUOTE, encoding="utf-8")
    cards = [{"cards": [TYPED_CARD]}, GOOD_ANSWER, importance_answer("2")]
    provider = FakeProvider([*cards, *card_maker, {"cards": []}])
    answer_checker = FakeProvider(grades)
    monkeypatch.setattr(eval_generation, "get_settings", lambda: llm_settings(**MOCK_FOR_BOTH))
    monkeypatch.setattr(eval_generation, "get_card_maker", lambda settings: provider)
    monkeypatch.setattr(eval_generation, "get_answer_checker", lambda settings: answer_checker)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", str(notes)])

    assert eval_generation.main() == 0

    assert provider.responses == [] and answer_checker.responses == []
    return capsys.readouterr().out.splitlines()


def following(printed: list[str], first_line: str, count: int) -> list[str]:
    start = printed.index(first_line)
    return printed[start : start + count]


WRONG_GRADE = {"verdict": "wrong", "feedback": ""}
ASKED = other_answers_response("Other people.")


def test_evaluation_prints_a_cleared_question(monkeypatch, capsys, tmp_path, restore_loggers):
    printed = evaluate_typed_card(monkeypatch, capsys, tmp_path, [ASKED], [GRADE])

    assert following(printed, SUSPECTED[0], 6) == [*SUSPECTED, "  CLEARED"]


def test_evaluation_prints_a_rewritten_question(monkeypatch, capsys, tmp_path, restore_loggers):
    card_maker = [ASKED, REWRITE, GOOD_ANSWER, NO_OTHER_ANSWERS]

    printed = evaluate_typed_card(monkeypatch, capsys, tmp_path, card_maker, [WRONG_GRADE])

    assert following(printed, "  REWRITTEN: What does harm come from, as judged by us?", 5)[1:] == [
        "      answer:",
        "        Our judgement.",
        "      quote:",
        f"        {EXAMPLE_QUOTE}",
    ]


def test_evaluation_says_why_a_question_is_left_out(monkeypatch, capsys, tmp_path, restore_loggers):
    card_maker = [ASKED, {"possible": False}]

    printed = evaluate_typed_card(monkeypatch, capsys, tmp_path, card_maker, [WRONG_GRADE])

    assert "  LEFT OUT AS UNFAIR" in printed
    assert any(line.startswith("  No fair question could be made") for line in printed)
    assert "Kept 1 cards, dropped 0 because of a problem." in printed


def test_evaluation_says_why_the_new_question_is_left_out_too(monkeypatch, capsys, tmp_path, restore_loggers):
    card_maker = [ASKED, REWRITE, GOOD_ANSWER, ASKED]

    printed = evaluate_typed_card(monkeypatch, capsys, tmp_path, card_maker, [WRONG_GRADE, WRONG_GRADE])

    assert "  LEFT OUT AS UNFAIR" in printed
    assert any(line.startswith("  No fair question: the new one") for line in printed)


def test_evaluation_counts_a_rewrite_that_the_checks_refuse(monkeypatch, capsys, tmp_path, restore_loggers):
    card_maker = [ASKED, REWRITE | {"source_quote": "Harm comes from the gods."}]

    printed = evaluate_typed_card(monkeypatch, capsys, tmp_path, card_maker, [WRONG_GRADE])

    assert any(line.startswith("  DROPPED: ") for line in printed)
    assert "  LEFT OUT AS UNFAIR" in printed
    assert "Kept 1 cards, dropped 1 because of a problem." in printed


def test_evaluation_goes_on_after_a_failed_check(monkeypatch, capsys, tmp_path, restore_loggers):
    printed = evaluate_typed_card(monkeypatch, capsys, tmp_path, [ASKED], [LLMError("Ollama timed out")])

    assert "  NOT CHECKED: Ollama timed out" in printed
    assert "Kept 1 cards, dropped 0 because of a problem." in printed


def test_evaluation_does_not_check_a_detail(capsys, tmp_path):
    notes = tmp_path / "notes.md"
    notes.write_text(EXAMPLE_QUOTE, encoding="utf-8")
    cards = [{"cards": [TYPED_CARD]}, GOOD_ANSWER, importance_answer("1")]
    provider = FakeProvider([*cards, {"cards": []}])

    eval_generation.evaluate_file(provider, FakeProvider(), notes, all_kinds=False)

    assert provider.responses == []
    assert "SUSPECTED" not in capsys.readouterr().out


def test_evaluation_prints_the_timeline_what_was_dropped_and_the_questions(
    monkeypatch, capsys, tmp_path, restore_loggers
):
    notes = tmp_path / "english_kings.md"
    reigns = [("Henry VII", "1485", "1509"), ("Henry VIII", "1509", "1547"), ("Edward VI", "1547", "1553")]
    lines = [f"{name} ruled from {start} to {end}." for name, start, end in reigns]
    notes.write_text("\n".join([*lines, "A war raged from 1486 to 1550."]), encoding="utf-8")
    spanning = ruler("A war", "1486", "1550") | {"quote": "A war raged from 1486 to 1550"}
    not_in_notes = ruler("Mary I", "1553", "1558")
    answer = things(*[ruler(*reign) for reign in reigns], spanning, not_in_notes)
    monkeypatch.setattr(eval_generation, "get_settings", lambda: llm_settings(**MOCK_FOR_BOTH))
    monkeypatch.setattr(eval_generation, "get_card_maker", lambda settings: FakeProvider([answer]))
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", "--timeline", str(notes)])

    assert eval_generation.main() == 0

    output = capsys.readouterr().out
    assert "[ruled] from 1485 to 1509 | Henry VII | Kings of England" in output
    assert "DROPPED: Dropped from the timeline (its quote is not in the notes)" in output
    assert "Left 'A war' out of the questions" in output
    assert "Kings of England: who ruled when?" in output
    assert "from 1547 to 1553 → Edward VI" in output
    assert "4 things found, 1 question." in output
    # No year is missing, so there is no search, which would have failed with this provider.
    assert "NOT LOOKED UP" not in output


def evaluate_a_timeline_without_a_year(
    monkeypatch, tmp_path, settings, *arguments, responses
) -> FakeProvider:
    notes = tmp_path / "english_kings.md"
    notes.write_text("Stephen was a king.", encoding="utf-8")
    provider = FakeProvider([things(undated_ruler("Stephen")), *responses])
    monkeypatch.setattr(eval_generation, "get_settings", lambda: llm_settings(**settings))
    monkeypatch.setattr(eval_generation, "get_card_maker", lambda settings: provider)
    monkeypatch.setattr(sys, "argv", ["eval_generation.py", "--timeline", str(notes), *arguments])
    assert eval_generation.main() == 0
    return provider


def test_evaluation_looks_up_missing_years_and_says_so_first(monkeypatch, capsys, tmp_path, restore_loggers):
    result = search_result(years_found("Stephen", "1135", "1154"), years_found("John", "1199", "1216"))

    provider = evaluate_a_timeline_without_a_year(
        monkeypatch, tmp_path, CLAUDE_MAKES_CARDS, "--search", responses=[result]
    )

    output = capsys.readouterr().out
    assert [call.searched for call in provider.calls] == [False, True]
    assert output.index("which costs extra") < output.index("--- Found ---")
    assert "[ruled] 1135 - 1154 | Stephen | Kings of England | https://example.com/kings" in output


@pytest.mark.parametrize(
    "settings, arguments",
    [(CLAUDE_MAKES_CARDS, []), ({}, ["--search"])],
    ids=["not asked to", "can't search"],
)
def test_evaluation_without_a_search(monkeypatch, capsys, tmp_path, restore_loggers, settings, arguments):
    provider = evaluate_a_timeline_without_a_year(monkeypatch, tmp_path, settings, *arguments, responses=[])

    output = capsys.readouterr().out
    assert len(provider.calls) == 1
    assert "costs extra" not in output
    assert "[ruled] no year | Stephen" in output


def test_evaluation_says_when_the_search_fails(monkeypatch, capsys, tmp_path, restore_loggers):
    failure = LLMError("The connection broke off.")

    evaluate_a_timeline_without_a_year(
        monkeypatch, tmp_path, CLAUDE_MAKES_CARDS, "--search", responses=[failure]
    )

    output = capsys.readouterr().out
    assert "NOT LOOKED UP: The connection broke off." in output
    assert "0 questions." in output
