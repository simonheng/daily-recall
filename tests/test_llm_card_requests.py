"""Tests for quiz/llm/card_requests.py: what is asked of the model, and what comes back."""

import copy
import logging

import pytest

from quiz.llm.base import LLMError
from quiz.llm.card_prompts import GENERATION_PROMPT
from quiz.llm.card_requests import generate_cards, generate_comparison, generate_special_card
from quiz.llm.fake import FakeProvider
from quiz.question_types.compare_topics import COMPARISON_PROMPT
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import SPECIAL_KINDS, TYPES_BY_KIND
from tests.raw_cards import (
    ASSYRIA,
    COMPARISON,
    GOOD_CHOICES,
    GOOD_PUZZLE,
    OTHER_SECTION,
    SECTION,
    SPECIAL_CARDS,
    free_text,
    multiple_choice,
    special_card,
)

# --- generate_cards ---


def test_returns_grounded_cards_and_sends_section_in_prompt():
    provider = FakeProvider([{"cards": [free_text(), multiple_choice(GOOD_CHOICES)]}])

    cards = generate_cards(provider, "Meditations", SECTION)

    assert [card.kind for card in cards] == ["free_text", "multiple_choice"]
    assert cards[0].choices is None
    assert cards[1].choices == GOOD_CHOICES
    assert [card.content for card in cards] == [None, None]
    call = provider.calls[0]
    assert call.user.startswith("Title: Meditations\n")
    assert SECTION in call.user
    assert call.schema == GENERATION_PROMPT.schema


def test_drops_card_whose_quote_is_not_in_section():
    invented = free_text(quote="Virtue is the only good, said Zeno of Citium.")
    provider = FakeProvider([{"cards": [invented, free_text()]}])

    cards = generate_cards(provider, "Meditations", SECTION)

    assert len(cards) == 1
    assert cards[0].source_quote == free_text()["source_quote"]


@pytest.mark.parametrize(
    "choices, answer",
    [
        (["Our judgements", "Other people", "Bad luck"], "Our judgements"),  # only 3
        (["Our judgements", "Other people", "Bad luck", "other people"], "Our judgements"),  # duplicate
        (["Fate", "Other people", "Bad luck", "The gods"], "Our judgements"),  # answer missing
        (["Our judgements", "", "Bad luck", "The gods"], "Our judgements"),  # empty choice
        (None, "Our judgements"),
    ],
)
def test_drops_invalid_multiple_choice(choices, answer):
    provider = FakeProvider([{"cards": [multiple_choice(choices, answer)]}])

    assert generate_cards(provider, "Meditations", SECTION) == []


def test_drops_malformed_cards_without_failing():
    unknown_kind = free_text() | {"kind": "essay"}
    no_question = free_text() | {"question": "  "}
    provider = FakeProvider([{"cards": ["not a dict", unknown_kind, no_question, free_text()]}])

    cards = generate_cards(provider, "Meditations", SECTION)

    assert len(cards) == 1


@pytest.mark.parametrize(
    "response", [{"something": "else"}, {"cards": None}, {"cards": "none"}, {"cards": []}]
)
def test_no_usable_cards_key_gives_no_cards(response):
    provider = FakeProvider([response, response, response])

    assert generate_cards(provider, "Meditations", SECTION) == []
    assert generate_special_card(provider, Kind.ORDER_EVENTS, "Meditations", SECTION) is None
    assert generate_comparison(provider, "Meditations", SECTION, "Rome", OTHER_SECTION) is None


def test_llm_error_is_passed_on():
    provider = FakeProvider([LLMError("down"), LLMError("down"), LLMError("down")])

    with pytest.raises(LLMError):
        generate_cards(provider, "Meditations", SECTION)
    with pytest.raises(LLMError):
        generate_special_card(provider, Kind.WHO_AM_I, "Meditations", SECTION)
    with pytest.raises(LLMError):
        generate_comparison(provider, "Meditations", SECTION, "Rome", OTHER_SECTION)


# --- generate_special_card ---


@pytest.mark.parametrize("kind", SPECIAL_KINDS)
def test_makes_one_special_card_with_the_prompt_of_its_kind(kind):
    # The LLM is not asked for the kind, so its answer does not have one.
    provider = FakeProvider([{"cards": [copy.deepcopy(SPECIAL_CARDS[kind])]}, GOOD_PUZZLE])

    card = generate_special_card(provider, kind, "Assyria", ASSYRIA)

    assert card.kind == kind
    assert card.question and card.answer and card.source_quote
    assert card.choices is None
    if TYPES_BY_KIND[kind].model_fields:
        assert card.content == SPECIAL_CARDS[kind]["content"]
    else:
        assert card.content is None
    call = provider.calls[0]
    assert call.system == TYPES_BY_KIND[kind].special_prompt.system
    assert call.schema == TYPES_BY_KIND[kind].special_prompt.schema
    assert "Assyria" in call.user and ASSYRIA in call.user


def test_takes_the_first_valid_special_card():
    invalid = {"question": "Put these in order.", "content": {"events": []}}
    cards = [invalid, "nonsense", SPECIAL_CARDS[Kind.ORDER_EVENTS]]
    provider = FakeProvider([{"cards": cards}, GOOD_PUZZLE])

    card = generate_special_card(provider, Kind.ORDER_EVENTS, "Assyria", ASSYRIA)

    assert card.question == "Put the deeds of these kings in order."


def test_special_card_is_none_when_the_card_is_invalid():
    invalid = {"question": "Put these in order.", "content": {"events": []}}
    provider = FakeProvider([{"cards": [invalid]}])

    assert generate_special_card(provider, Kind.ORDER_EVENTS, "Assyria", ASSYRIA) is None


# --- The second check of a puzzle ---

# Each puzzle as the LLM reads it when it is asked whether it is good. A view to defend is asked about too.
PUZZLES_AS_TEXT = {
    Kind.ORDER_EVENTS: """\
Question: Put the deeds of these kings in order.
Events in the intended order:
1. The army is reformed
2. Samaria falls
3. Nineveh becomes the capital""",
    Kind.MATCH_PAIRS: """\
Question: Match each king with his deed.
Items and their intended matches:
- Tiglath-Pileser III -> Reformed the army
- Sargon II -> Took Samaria
- Sennacherib -> Moved the capital""",
    Kind.SORT_GROUPS: """\
Question: Before or after the fall of Samaria?
Groups: Before, After
Statements and their intended group:
- The army reform -> Before
- The new capital -> After
- The end of Nineveh -> After
- The library -> After""",
    Kind.DEFEND_VIEW: """\
Question: Assyria owed its power to its army.
Expected defence: Its rise began with a reform of the army, and new conquests followed.""",
}


@pytest.mark.parametrize("kind", PUZZLES_AS_TEXT)
def test_a_puzzle_is_kept_when_the_llm_finds_it_good(kind):
    provider = FakeProvider([{"cards": [special_card(kind)]}, GOOD_PUZZLE])

    card = generate_special_card(provider, kind, "Assyria", ASSYRIA)

    assert card.kind == kind
    check = provider.calls[1]
    assert check.system == TYPES_BY_KIND[kind].puzzle_check.system
    assert check.schema == TYPES_BY_KIND[kind].puzzle_check.schema
    assert check.user == (
        f"Notes:\n<section>\n{ASSYRIA}\n</section>\n\nPuzzle:\n{PUZZLES_AS_TEXT[kind]}\n\nCheck this puzzle."
    )


@pytest.mark.parametrize("kind", PUZZLES_AS_TEXT)
@pytest.mark.parametrize(
    "answer",
    [
        {"reason": "Loose facts.", "good": False},
        {"reason": "Loose facts."},
        {"reason": "Loose facts.", "good": "true"},
        {"reason": "Loose facts.", "good": 1},
    ],
)
def test_a_puzzle_is_dropped_unless_the_llm_says_it_is_good(kind, answer, caplog):
    caplog.set_level(logging.INFO)
    provider = FakeProvider([{"cards": [special_card(kind)]}, answer])

    assert generate_special_card(provider, kind, "Assyria", ASSYRIA) is None

    (message,) = caplog.messages
    assert message.startswith("Dropped card (")
    assert "Loose facts." in message


def test_a_failed_puzzle_check_is_passed_on():
    provider = FakeProvider([{"cards": [special_card(Kind.MATCH_PAIRS)]}, LLMError("down")])

    with pytest.raises(LLMError):
        generate_special_card(provider, Kind.MATCH_PAIRS, "Assyria", ASSYRIA)


@pytest.mark.parametrize("kind", [kind for kind in SPECIAL_KINDS if kind not in PUZZLES_AS_TEXT])
def test_other_special_cards_are_not_checked_a_second_time(kind):
    provider = FakeProvider([{"cards": [special_card(kind)]}])

    assert generate_special_card(provider, kind, "Assyria", ASSYRIA) is not None
    assert len(provider.calls) == 1


def test_a_puzzle_that_fails_the_apps_own_checks_is_not_sent_to_the_llm():
    invalid = {"question": "Put these in order.", "content": {"events": []}}
    provider = FakeProvider([{"cards": [invalid]}])

    assert generate_special_card(provider, Kind.ORDER_EVENTS, "Assyria", ASSYRIA) is None
    assert len(provider.calls) == 1


def test_the_reasons_for_a_view_are_not_part_of_the_card():
    reasons = {"reasons": ["the army was reformed", "new conquests followed"]}
    view = special_card(Kind.DEFEND_VIEW)
    provider = FakeProvider([{"cards": [view | reasons]}, GOOD_PUZZLE, {"cards": [view]}, GOOD_PUZZLE])

    with_reasons = generate_special_card(provider, Kind.DEFEND_VIEW, "Assyria", ASSYRIA)
    without_reasons = generate_special_card(provider, Kind.DEFEND_VIEW, "Assyria", ASSYRIA)

    assert with_reasons == without_reasons
    assert with_reasons.content is None


def test_braces_in_a_view_are_sent_unchanged_to_its_check():
    braces = "set {theory} and {} and {0}"
    section = f"He wrote {braces} in his notes."
    view = special_card(Kind.DEFEND_VIEW) | {"question": braces, "answer": braces, "source_quote": section}
    provider = FakeProvider([{"cards": [view]}, GOOD_PUZZLE])

    generate_special_card(provider, Kind.DEFEND_VIEW, "Assyria", section)

    assert provider.calls[1].user.count(braces) == 3


# --- generate_comparison ---


def test_makes_a_comparison_with_a_quote_from_each_topic():
    provider = FakeProvider([{"cards": [COMPARISON]}])

    card = generate_comparison(provider, "Assyria", ASSYRIA, "SPQR", OTHER_SECTION)

    assert card.kind == Kind.COMPARE_TOPICS
    assert card.source_quote == "He was cruel to his enemies"
    assert card.content == {"other_quote": "Rome gave conquered peoples citizenship"}
    call = provider.calls[0]
    assert call.schema == COMPARISON_PROMPT.schema
    assert f"First title: Assyria\n\nFirst notes:\n<section>\n{ASSYRIA}\n</section>" in call.user
    second_notes = f"<other_section>\n{OTHER_SECTION}\n</other_section>"
    assert f"Second title: SPQR\n\nSecond notes:\n{second_notes}" in call.user
