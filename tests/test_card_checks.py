"""Tests for quiz/cards/checks.py: which cards are kept, and why the others are not."""

import pytest

from quiz.cards.checks import validate_generated_card
from quiz.models import Card
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import TYPES_BY_KIND, load_content
from tests.raw_cards import (
    ASSYRIA,
    COMPARISON,
    GOOD_CHOICES,
    OTHER_SECTION,
    SECTION,
    SPECIAL_CARDS,
    free_text,
    multiple_choice,
    special_card,
)


def test_flashcards_are_gone():
    check = validate_generated_card(free_text() | {"kind": "flashcard"}, SECTION)

    assert check.card is None
    assert "unknown kind" in check.problem


@pytest.mark.parametrize(
    "change, problem",
    [
        ({"source_quote": OTHER_SECTION}, "this quote is not in the notes"),
        ({"content": {"other_quote": "He was cruel to his enemies"}}, "not in the other topic's notes"),
        ({"content": {}}, "other_quote: Field required"),
    ],
)
def test_comparison_needs_each_quote_in_its_own_topic(change, problem):
    raw_card = COMPARISON | {"kind": Kind.COMPARE_TOPICS} | change

    check = validate_generated_card(raw_card, ASSYRIA, OTHER_SECTION)

    assert check.card is None
    assert problem in check.problem


def test_item_kinds_get_answer_and_quote_from_their_content():
    raw_card = special_card(Kind.MATCH_PAIRS) | {"answer": "made up", "source_quote": "made up"}

    card = validate_generated_card(raw_card, ASSYRIA).card

    assert card.answer.splitlines()[1] == "Sargon II → Took Samaria"
    assert card.source_quote.splitlines() == [
        "reformed the army",
        "Sargon II took Samaria",
        "made Nineveh the capital",
    ]


def test_who_am_i_has_its_own_answer_but_gets_its_quote_from_the_clues():
    raw_card = special_card(Kind.WHO_AM_I) | {"source_quote": "made up"}

    card = validate_generated_card(raw_card, ASSYRIA).card

    assert card.answer == "Ashurbanipal"
    assert card.source_quote.splitlines() == [
        "He was cruel to his enemies",
        "Ashurbanipal collected a great library",
        "a great library of clay tablets",
    ]


def test_spot_mistake_and_who_am_i_have_a_standard_question():
    for kind in [Kind.SPOT_MISTAKE, Kind.WHO_AM_I]:
        assert "question" not in SPECIAL_CARDS[kind]
        assert validate_generated_card(special_card(kind), ASSYRIA).card.question.endswith("?")


@pytest.mark.parametrize(
    "kind, items, field",
    [
        (Kind.ORDER_EVENTS, "events", "quote"),
        (Kind.MATCH_PAIRS, "pairs", "quote"),
        (Kind.SORT_GROUPS, "statements", "quote"),
        (Kind.WHO_AM_I, "clues", "quote"),
    ],
)
def test_one_invented_quote_drops_the_whole_card(kind, items, field):
    raw_card = special_card(kind)
    raw_card["content"][items][-1][field] = "Darius built the royal road to Sardis"

    check = validate_generated_card(raw_card, ASSYRIA)

    assert check.card is None
    assert check.problem == "this quote is not in the notes: Darius built the royal road to Sardis"


def test_a_missing_field_in_the_content_is_named_in_the_problem():
    raw_card = special_card(Kind.ORDER_EVENTS)
    del raw_card["content"]["events"][1]["quote"]

    assert validate_generated_card(raw_card, ASSYRIA).problem == "events.1.quote: Field required"


def test_content_rules_are_reported_in_plain_words():
    raw_card = special_card(Kind.SORT_GROUPS)
    raw_card["content"]["groups"] = ["Before", "before"]

    assert validate_generated_card(raw_card, ASSYRIA).problem == "The groups must all be different."


def test_the_passage_with_a_mistake_must_be_word_for_word_in_the_notes():
    raw_card = special_card(Kind.SPOT_MISTAKE)
    # As a normal quote this is close enough, but here it would be a second mistake.
    raw_card["content"]["passage"] = "The Medes and Babylonians destroyed Nineveh in 614 BC."

    check = validate_generated_card(raw_card, ASSYRIA)

    assert check.card is None
    assert check.problem == "the passage is not word for word in the notes"


def test_a_passage_may_run_over_lines_and_list_markers():
    raw_card = special_card(Kind.SPOT_MISTAKE)
    raw_card["content"] = {
        "passage": "Ashurbanipal collected a great library of clay tablets. He was cruel to his enemies.",
        "original_phrase": "clay",
        "wrong_phrase": "gold",
    }

    assert validate_generated_card(raw_card, ASSYRIA).problem == ""


def test_a_clue_must_not_contain_the_answer():
    raw_card = special_card(Kind.WHO_AM_I)
    raw_card["content"]["clues"][2]["text"] = "My name is ASHURBANIPAL."

    assert validate_generated_card(raw_card, ASSYRIA).problem == "a clue contains the answer"


def test_a_statement_must_not_contain_the_name_of_a_group():
    raw_card = special_card(Kind.SORT_GROUPS)
    raw_card["content"]["statements"][1]["text"] = "The new capital, after Samaria"

    assert validate_generated_card(raw_card, ASSYRIA).problem == "a statement contains the name of a group"


def test_a_match_must_not_contain_its_own_item():
    raw_card = special_card(Kind.MATCH_PAIRS)
    raw_card["content"]["pairs"][1]["right"] = "Samaria, taken by Sargon II"

    assert validate_generated_card(raw_card, ASSYRIA).problem == "a match contains the item it belongs to"


ODD_VALUES = [None, 7, True, "", [], {}, [None], [[]], [{}], {"events": None}, {"clues": [1, 2, 3]}]


@pytest.mark.parametrize("odd_value", ODD_VALUES)
@pytest.mark.parametrize("kind", list(Kind))
def test_odd_llm_output_never_raises(kind, odd_value):
    valid_cards = {
        Kind.FREE_TEXT: free_text(),
        Kind.MULTIPLE_CHOICE: multiple_choice(GOOD_CHOICES),
        Kind.COMPARE_TOPICS: COMPARISON | {"kind": kind},
    }
    raw_card = valid_cards.get(kind) or special_card(kind)
    needed_fields = ["kind"]
    if TYPES_BY_KIND[kind].model_fields:
        needed_fields.append("content")
    if load_content(Card(kind=kind, content=raw_card.get("content"))).solution() is None:
        needed_fields.append("answer")
    if "source_quote" in raw_card:
        needed_fields.append("source_quote")

    for field in needed_fields:
        check = validate_generated_card(raw_card | {field: odd_value}, SECTION + ASSYRIA, OTHER_SECTION)
        assert check.card is None
        assert check.problem

    # Odd values one level deeper, inside the content.
    for field in raw_card.get("content", {}):
        odd_content = raw_card["content"] | {field: odd_value}
        check = validate_generated_card(raw_card | {"content": odd_content}, ASSYRIA, OTHER_SECTION)
        assert check.problem


@pytest.mark.parametrize("raw_card", ODD_VALUES)
def test_an_odd_card_never_raises(raw_card):
    assert validate_generated_card(raw_card, SECTION).problem
