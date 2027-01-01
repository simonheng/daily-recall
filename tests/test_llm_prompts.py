import json
import re

import pytest

from quiz.cards.checks import validate_generated_card
from quiz.llm.answer_prompts import GRADING_SCHEMA, GRADING_SYSTEM_PROMPT, GRADING_USER_PROMPT
from quiz.llm.card_prompts import (
    GENERATION_PROMPT,
    SECTION_AFTER_ANOTHER_USER_PROMPT,
    SECTION_USER_PROMPT,
)
from quiz.llm.card_requests import generate_cards, generate_comparison, generate_special_card
from quiz.llm.fake import FakeProvider
from quiz.llm.grading import grade_answer
from quiz.llm.puzzle_checks import PUZZLE_CHECK_USER_PROMPT, check_puzzle
from quiz.llm.timeline import TIMELINE_SYSTEM_PROMPT, TIMELINE_USER_PROMPT
from quiz.question_types.compare_topics import (
    COMPARISON_PROMPT,
    COMPARISON_USER_PROMPT,
    EXAMPLE_FIRST_NOTES,
    EXAMPLE_SECOND_NOTES,
)
from quiz.question_types.defend_view import (
    DEBATE_VERDICT_SYSTEM_PROMPT,
    DEBATE_VERDICT_USER_PROMPT,
    OBJECTION_SCHEMA,
    OBJECTION_SYSTEM_PROMPT,
    OBJECTION_USER_PROMPT,
    judge_debate,
    raise_objection,
)
from quiz.question_types.free_text import (
    ANSWER_CHECK_SYSTEM_PROMPT,
    ANSWER_CHECK_USER_PROMPT,
    SHORTEN_SYSTEM_PROMPT,
    SHORTEN_USER_PROMPT,
    check_answer,
    shorten_answer,
)
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import PUZZLE_CHECKS, SPECIAL_KINDS, TYPES_BY_KIND
from quiz.question_types.who_am_i import (
    GUESS_SCHEMA,
    GUESS_SYSTEM_PROMPT,
    GUESS_USER_PROMPT,
    is_right_guess,
)

SPECIAL_PROMPTS = [TYPES_BY_KIND[kind].special_prompt for kind in SPECIAL_KINDS]
ALL_CARD_PROMPTS = [GENERATION_PROMPT, *SPECIAL_PROMPTS, COMPARISON_PROMPT]

# Everything we write to the model ourselves. The examples of the card prompts are about notes of their own.
INSTRUCTIONS_AND_TEMPLATES = [
    *[prompt.system.split("Example notes:")[0] for prompt in ALL_CARD_PROMPTS],
    GRADING_SYSTEM_PROMPT,
    ANSWER_CHECK_SYSTEM_PROMPT,
    ANSWER_CHECK_USER_PROMPT,
    SHORTEN_SYSTEM_PROMPT,
    SHORTEN_USER_PROMPT,
    GUESS_SYSTEM_PROMPT,
    OBJECTION_SYSTEM_PROMPT,
    DEBATE_VERDICT_SYSTEM_PROMPT,
    TIMELINE_SYSTEM_PROMPT.split("Example notes:")[0],
    TIMELINE_USER_PROMPT,
    *[check.system for check in PUZZLE_CHECKS.values()],
    PUZZLE_CHECK_USER_PROMPT,
    SECTION_USER_PROMPT,
    SECTION_AFTER_ANOTHER_USER_PROMPT,
    COMPARISON_USER_PROMPT,
    GRADING_USER_PROMPT,
    GUESS_USER_PROMPT,
    OBJECTION_USER_PROMPT,
    DEBATE_VERDICT_USER_PROMPT,
]

# What the reader wrote may look like a placeholder or like JSON.
BRACES = 'set {theory} and {} and {0} and {"cards": []}'


@pytest.mark.parametrize("kind", SPECIAL_KINDS)
def test_the_example_of_a_special_kind_is_a_valid_card(kind):
    prompt = TYPES_BY_KIND[kind].special_prompt

    card = validate_generated_card(prompt.example_cards[0] | {"kind": kind}, prompt.example_notes)

    assert card.kind == kind


def test_the_examples_of_plain_cards_are_valid():
    for example_card in GENERATION_PROMPT.example_cards:
        # Raises InvalidCardError, with the reason, for a card that can't be used.
        validate_generated_card(example_card, GENERATION_PROMPT.example_notes)


def test_the_example_comparison_is_valid():
    example_card = COMPARISON_PROMPT.example_cards[0] | {"kind": Kind.COMPARE_TOPICS}

    card = validate_generated_card(example_card, EXAMPLE_FIRST_NOTES, EXAMPLE_SECOND_NOTES)

    assert card.kind == Kind.COMPARE_TOPICS


@pytest.mark.parametrize("prompt", ALL_CARD_PROMPTS)
def test_card_prompts_allow_an_empty_answer_and_show_the_example_as_json(prompt):
    assert 'answer {"cards": []}' in prompt.system
    example_answer = prompt.system.split("Example answer:\n")[1]
    assert json.loads(example_answer) == {"cards": prompt.example_cards}


@pytest.mark.parametrize("prompt", ALL_CARD_PROMPTS)
def test_the_example_has_exactly_the_fields_of_the_schema(prompt):
    for example_card in prompt.example_cards:
        assert_fits_schema(example_card, prompt.card_schema)


def assert_fits_schema(value: object, schema: dict) -> None:
    """Also makes sure that the schemas only use the few simple constructs of quiz/llm/schemas.py."""
    match schema["type"]:
        case "object":
            assert set(schema) == {"type", "properties", "required", "additionalProperties"}
            assert schema["additionalProperties"] is False
            assert set(value) == set(schema["properties"]) == set(schema["required"])
            for name, property_schema in schema["properties"].items():
                assert_fits_schema(value[name], property_schema)
        case "array":
            assert set(schema) == {"type", "items", "maxItems"}
            assert len(value) <= schema["maxItems"]
            for item in value:
                assert_fits_schema(item, schema["items"])
        case "string":
            assert isinstance(value, str)
            assert value in schema.get("enum", [value])
        case "boolean":
            assert isinstance(value, bool)
        case _:
            pytest.fail(f"unexpected type {schema['type']}")


def test_schemas_of_the_answers_while_quizzing_are_small_objects():
    assert list(GRADING_SCHEMA["properties"]) == ["verdict", "feedback"]
    assert GUESS_SCHEMA["properties"] == {"same": {"type": "boolean"}}
    assert OBJECTION_SCHEMA["required"] == ["objection"]


def test_the_puzzles_and_the_view_are_checked_a_second_time():
    checked_kinds = [Kind.ORDER_EVENTS, Kind.MATCH_PAIRS, Kind.SORT_GROUPS, Kind.DEFEND_VIEW]

    assert list(PUZZLE_CHECKS) == checked_kinds


@pytest.mark.parametrize("check", PUZZLE_CHECKS.values())
def test_a_puzzle_check_explains_every_field_and_gives_its_verdict_last(check):
    fields = list(check.schema["properties"])

    assert fields[-2:] == ["reason", "good"]
    assert check.schema["required"] == fields
    assert check.schema["properties"]["good"] == {"type": "boolean"}
    for field in fields:
        assert f'"{field}"' in check.system


def test_the_model_thinks_about_a_view_before_it_writes_and_judges_it():
    card_fields = list(TYPES_BY_KIND[Kind.DEFEND_VIEW].special_prompt.card_schema["properties"])
    check_fields = list(PUZZLE_CHECKS[Kind.DEFEND_VIEW].schema["properties"])

    assert card_fields == ["reasons", "question", "answer", "source_quote"]
    assert check_fields == [
        "means",
        "clear_alone",
        "plain_words",
        "against",
        "supported",
        "can_disagree",
        "reason",
        "good",
    ]


def test_the_card_prompt_asks_why_only_when_the_notes_give_the_cause():
    assert (
        '- Ask "why" or "what caused" only when the notes themselves give the cause. '
        "What something was like, or what\n"
        "  happened during it, is not its cause: then ask what happened.\n"
    ) in GENERATION_PROMPT.system


def test_the_card_prompt_asks_why_only_when_one_answer_is_sensible():
    assert '- A "why" or "what caused" must have only one sensible answer.' in GENERATION_PROMPT.system


def test_the_card_prompt_asks_for_a_card_per_idea_up_to_ten():
    assert "Make a card for every idea in the notes that is worth remembering" in GENERATION_PROMPT.system
    assert GENERATION_PROMPT.schema["properties"]["cards"]["maxItems"] == 10


@pytest.mark.parametrize("prompt_text", INSTRUCTIONS_AND_TEMPLATES)
def test_no_prompt_assumes_that_the_notes_are_on_a_book_or_on_philosophy(prompt_text):
    # One line names a book as one of the things notes can be on.
    lines = [line for line in prompt_text.splitlines() if "for example on a book" not in line]

    assert not re.search(r"\b(books?|philosophy)\b", "\n".join(lines), re.IGNORECASE)


def test_braces_in_the_readers_texts_are_sent_unchanged():
    no_cards = {"cards": []}
    grade = {"verdict": "correct", "feedback": ""}
    provider = FakeProvider(
        [no_cards, no_cards, no_cards, grade, {"same": True}, {"objection": "Why?"}, grade]
    )

    list(generate_cards(provider, BRACES, BRACES))
    generate_special_card(provider, SPECIAL_KINDS[0], BRACES, BRACES)
    generate_comparison(provider, BRACES, BRACES, BRACES, BRACES)
    grade_answer(provider, BRACES, BRACES, BRACES, BRACES)
    is_right_guess(provider, "Set theory", BRACES)
    raise_objection(provider, BRACES, BRACES, BRACES)
    judge_debate(provider, BRACES, BRACES, BRACES, BRACES, BRACES, BRACES)

    texts_per_call = [call.user.count(BRACES) for call in provider.calls]
    assert texts_per_call == [2, 2, 4, 4, 1, 3, 6]


def test_braces_in_the_section_before_are_sent_unchanged():
    provider = FakeProvider([{"cards": []}])

    list(generate_cards(provider, BRACES, BRACES, BRACES))

    assert provider.calls[0].user.count(BRACES) == 3


def test_braces_in_a_free_text_card_are_sent_unchanged_to_its_check():
    provider = FakeProvider([{"good": True}, {"answer": ""}])

    check_answer(provider, BRACES, BRACES)
    shorten_answer(provider, BRACES, BRACES, BRACES)

    assert [call.user.count(BRACES) for call in provider.calls] == [2, 3]


def test_braces_in_notes_and_puzzles_are_sent_unchanged_to_the_check():
    provider = FakeProvider([{"reason": "", "good": True}])

    check_puzzle(provider, PUZZLE_CHECKS[Kind.MATCH_PAIRS], BRACES, BRACES, BRACES)

    assert provider.calls[0].user.count(BRACES) == 3
