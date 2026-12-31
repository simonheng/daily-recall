from dataclasses import replace
from itertools import chain
from pathlib import Path

import pytest

from quiz.llm.ai_chosen import SUGGEST_SYSTEM_PROMPT, suggest_cards
from quiz.llm.base import LLMError, get_answer_checker, get_card_maker
from quiz.llm.card_requests import generate_cards, generate_comparison, generate_special_card
from quiz.llm.fairness import QuestionCheck, check_question, find_other_answers
from quiz.llm.grading import grade_answer
from quiz.llm.importance import find_minor_cards
from quiz.llm.mock import MockProvider
from quiz.llm.mock_cards import make_mock_cards
from quiz.llm.timeline import look_up_years, read_timeline
from quiz.notes.chunking import split_into_sections
from quiz.question_types.defend_view import judge_debate, raise_objection
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import SPECIAL_KINDS
from quiz.question_types.who_am_i import is_right_guess
from tests.llm_settings import MOCK_FOR_BOTH, llm_settings

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"

SECTION = """## Book IV: The inner citadel

People seek retreats in the country or by the sea, but the best retreat is into your own mind.
Nowhere can a person find a quieter place than in their own soul. Marcus advises taking this
retreat often and renewing yourself there."""

ONE_SENTENCE = "Marcus believed the emperor must serve the common good."

# Notes as people type them: loose list items, wrapped lines, Markdown, accents and numbers.
ROUGH_NOTES = """# Assyrië
- **Tiglath-Pileser III** reformed the army in 745 BC (the first standing army?)
- "Terror" was a policy: cities that surrendered were spared, others were destroyed
- Sargon II, Sennacherib & Ashurbanipal ruled at the height of the empire

1. The café of history: élites wrote on clay tablets, and we still
   read those letters, notes and lists today. 2. In 612 BC Nineveh fell to the Medes and Babylonians.
Aramaic became the common language of the empire, and it stayed so for many centuries."""


def sample_sections() -> list[str]:
    sections = [ROUGH_NOTES, SECTION]
    for path in sorted(SAMPLES_DIR.glob("*.md")):
        sections += split_into_sections(path.read_text(encoding="utf-8"))
    return sections


def all_cards(provider, topic_title: str, section: str) -> list:
    """Everything generate_cards yields, as one list."""
    return list(chain.from_iterable(generate_cards(provider, topic_title, section)))


def test_both_models_can_be_the_mock():
    settings = llm_settings(**MOCK_FOR_BOTH)

    assert isinstance(get_card_maker(settings), MockProvider)
    assert isinstance(get_answer_checker(settings), MockProvider)


# --- Making cards ---


@pytest.mark.parametrize("section", sample_sections())
def test_keeps_every_mock_card_for_the_sample_notes(section):
    raw_cards = make_mock_cards(section)

    cards = all_cards(MockProvider(), "Meditations", section)

    assert len(cards) == len(raw_cards) == 3


@pytest.mark.parametrize("section", [section for section in sample_sections() if section != SECTION])
@pytest.mark.parametrize("kind", SPECIAL_KINDS)
def test_makes_a_valid_card_of_every_special_kind_for_the_sample_notes(kind, section):
    card = generate_special_card(MockProvider(), kind, "Meditations", section)

    assert card is not None
    assert card.kind == kind
    assert card == generate_special_card(MockProvider(), kind, "Meditations", section)


def test_makes_multiple_choice_and_free_text_cards_from_the_first_sentences():
    cards = all_cards(MockProvider(), "Meditations", SECTION)

    assert [card.kind for card in cards] == ["multiple_choice", "multiple_choice", "free_text"]
    multiple_choice, _, free_text = cards
    assert multiple_choice.answer == "retreats"
    assert "_____" in multiple_choice.question and "retreats" not in multiple_choice.question
    assert multiple_choice.source_quote.startswith("People seek retreats")
    assert multiple_choice.answer in multiple_choice.choices
    assert len({choice.lower() for choice in multiple_choice.choices}) == 4
    assert free_text.answer == free_text.source_quote


def test_multiple_choice_falls_back_to_fixed_wrong_choices():
    (card,) = all_cards(MockProvider(), "Meditations", ONE_SENTENCE + " Short line.")

    assert card.kind == "multiple_choice"
    assert {"virtue", "fate", "reason"} < set(card.choices)


def test_a_section_that_is_too_short_for_a_kind_gives_no_card():
    possible_kinds = [
        kind for kind in SPECIAL_KINDS if generate_special_card(MockProvider(), kind, "Notes", ONE_SENTENCE)
    ]

    assert possible_kinds == [Kind.SPOT_MISTAKE, Kind.WHO_AM_I]
    assert all_cards(MockProvider(), "Notes", "Too short.") == []
    assert generate_comparison(MockProvider(), "Notes", SECTION, "Other notes", "Too short.") is None


def test_who_am_i_skips_words_that_the_clues_use():
    # "letters" and "missing" are in every set of clues.
    section = "The king had his letters read to him. His son was often missing at war."

    assert generate_special_card(MockProvider(), Kind.WHO_AM_I, "Notes", section) is None


@pytest.mark.parametrize(("card_count", "minor"), [(1, []), (2, []), (3, [0]), (4, [0])])
def test_the_first_of_three_or_more_cards_is_a_detail(card_count, minor):
    (card, *_) = all_cards(MockProvider(), "Meditations", SECTION)

    assert list(find_minor_cards(MockProvider(), "Meditations", [card] * card_count)) == minor


def test_an_answer_with_because_is_taken_to_be_unfair_and_cannot_be_rewritten():
    (card, *_) = all_cards(MockProvider(), "Meditations", SECTION)
    reason_card = replace(card, answer="He retreats because his soul is quiet.")

    other_answers = find_other_answers(MockProvider(), "Meditations", [card, reason_card])

    assert other_answers == {1: "Mock answer (no LLM): for another reason."}
    result = check_question(
        MockProvider(), MockProvider(), "Meditations", SECTION, reason_card, other_answers[1]
    )
    assert result == QuestionCheck(other_answer=other_answers[1])


def test_compares_two_sections():
    card = generate_comparison(MockProvider(), "Meditations", SECTION, "Assyria", ROUGH_NOTES)

    assert card.source_quote.startswith("People seek retreats")
    assert "reformed the army" in card.content["other_quote"]
    assert card.question.startswith("Some of your notes say “")
    assert "”, others “" in card.question


# --- Judging what the reader typed ---


def grade(user_answer: str):
    return grade_answer(
        MockProvider(),
        question="Where does our disturbance come from?",
        expected_answer="Our disturbance comes only from our own judgements about things.",
        source_quote="Things themselves do not touch the soul.",
        user_answer=user_answer,
    )


def test_grading_by_word_overlap():
    assert grade("Disturbance comes only from judgements about things").verdict == "correct"
    assert grade("It comes from judgements").verdict == "partial"
    assert grade("From the gods").verdict == "wrong"
    assert grade("From the gods").feedback.startswith("Mock grade")


def test_a_guess_needs_a_word_of_the_answer():
    assert is_right_guess(MockProvider(), "Marcus Aurelius", "the emperor Marcus")
    assert not is_right_guess(MockProvider(), "Marcus Aurelius", "the emperor Nero")


def test_debate_from_objection_to_verdict():
    card = generate_special_card(MockProvider(), Kind.DEFEND_VIEW, "Meditations", SECTION)
    argument = "Nowhere can a person find a quieter place"

    objection = raise_objection(MockProvider(), card.question, SECTION, argument)
    assert "renewing yourself there." in objection

    def verdict(reply: str) -> str:
        grade = judge_debate(MockProvider(), card.question, SECTION, card.answer, argument, objection, reply)
        return grade.verdict

    assert verdict("than in their own soul") == "correct"


def test_objection_without_usable_notes():
    assert "Mock objection" in raise_objection(MockProvider(), "A view", "Short.", "My case")


def test_headings_with_two_years_become_rulers_of_one_group():
    notes = """# Kings

## Henry VII (1485 - 1509)

He ended a long war (of sorts).

- Henry VIII (1509–1547)

### Hammurabi (1810 - 1750 BC)

The court moved (twice) in 1600 - 1601."""

    entries = read_timeline(MockProvider(), "Kings", notes, [])

    assert [(entry.name, entry.start_year, entry.end_year) for entry in entries] == [
        ("Henry VII", 1485, 1509),
        ("Henry VIII", 1509, 1547),
        ("Hammurabi", -1810, -1750),
    ]
    assert {(entry.kind, entry.group_name) for entry in entries} == {("ruled", "Rulers")}


def test_a_name_with_a_question_mark_is_a_ruler_without_a_year_that_the_search_then_finds():
    notes = """## Henry VII (1485 - 1509)

## Stephen (?)

- John (?)"""
    entries = read_timeline(MockProvider(), "Kings", notes, [])

    assert [(entry.name, entry.start_year) for entry in entries] == [
        ("Henry VII", 1485),
        ("Stephen", None),
        ("John", None),
    ]

    found = look_up_years(MockProvider(), "Kings", entries[1:])

    assert [each.when_text for each in found] == ["1400 - 1415", "1420 - 1435"]
    assert all("no real source" in each.web_title for each in found)


def test_unknown_request_is_an_llm_error():
    with pytest.raises(LLMError):
        MockProvider().complete_json("system", "user", {"type": "object"})


# --- Facts from the internet -----------------------------------------------------------------------------


def test_gives_5_new_questions_then_2_then_none():
    known_questions = ["Where does our disturbance come from?"]
    suggested = []
    for _ in range(3):
        cards = suggest_cards(MockProvider(), "Meditations", known_questions, 5).cards
        known_questions += [card.question for card in cards]
        suggested.append(cards)

    assert [len(cards) for cards in suggested] == [5, 2, 0]
    every_card = [*suggested[0], *suggested[1]]
    assert len({card.question for card in every_card}) == 7
    assert all(card.question.startswith("Mock question (no LLM): ") for card in every_card)
    assert [card.web_url for card in every_card] == [
        f"https://example.com/mock-{number}" for number in range(1, 8)
    ]
    assert every_card[0].web_title == "Example page 1 (no real source)"
    assert max(len(card.web_title) for card in every_card) > 100


def test_refuses_to_search_for_a_request_it_does_not_know():
    with pytest.raises(LLMError, match="does not know"):
        MockProvider().search_and_complete_json(SUGGEST_SYSTEM_PROMPT + "?", "<questions></questions>", {})
