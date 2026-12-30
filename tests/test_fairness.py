"""Is a new typed question fair? The requests, and what comes of them."""

import json

import pytest

from quiz.cards.checks import GeneratedCard
from quiz.llm.answer_prompts import GRADING_SYSTEM_PROMPT
from quiz.llm.base import LLMError
from quiz.llm.fairness import (
    REWRITE_SYSTEM_PROMPT,
    SUSPECT_SYSTEM_PROMPT,
    QuestionCheck,
    check_question,
    find_other_answers,
)
from quiz.llm.fake import FakeProvider
from quiz.question_types.free_text import ANSWER_CHECK_SYSTEM_PROMPT, SHORTEN_SYSTEM_PROMPT
from quiz.question_types.kinds import Kind
from tests.raw_cards import GOOD_ANSWER, NO_OTHER_ANSWERS, other_answers_response, rewrite_response
from tests.test_llm_prompts import assert_fits_schema

SECTION = (
    "The bakery did well because it moved next to the station. A year later its new oven made better bread."
)
OTHER_ANSWER = "The new oven made better bread."
CORRECT = {"verdict": "correct", "feedback": ""}
PARTIAL = {"verdict": "partial", "feedback": ""}
WRONG = {"verdict": "wrong", "feedback": ""}
GOOD_REWRITE = rewrite_response(
    "What about its location helped the bakery do well?",
    "It was next to the station.",
    "it moved next to the station",
)
REWRITTEN_CARD = GeneratedCard(
    Kind.FREE_TEXT,
    "What about its location helped the bakery do well?",
    "It was next to the station.",
    choices=None,
    source_quote="it moved next to the station",
)


def card(question: str = "Why did the bakery do well?", answer: str = "It moved.") -> GeneratedCard:
    return GeneratedCard(Kind.FREE_TEXT, question, answer, choices=None, source_quote="The bakery did well")


def find_in(response: dict, card_count: int = 2) -> dict[int, str]:
    return find_other_answers(FakeProvider([response]), "Bakeries", [card() for _ in range(card_count)])


def one_other_answer(other_answer: object, unfair: object = True) -> dict:
    return {"cards": [{"number": "1", "other_answer": other_answer, "unfair": unfair}]}


# --- Which questions have another right answer ----------------------------------------------------


def test_the_request_has_the_title_and_every_card_with_its_number():
    provider = FakeProvider([NO_OTHER_ANSWERS])
    cards = [card("Why did the\nbakery do well?", "It moved."), card("What was new?", "The oven.")]

    find_other_answers(provider, "Bakeries", cards)

    (call,) = provider.calls
    assert call.system == SUSPECT_SYSTEM_PROMPT
    assert call.user == (
        "Title: Bakeries\n\n<cards>\n"
        "1. Why did the bakery do well? -> It moved.\n"
        "2. What was new? -> The oven.\n"
        "</cards>"
    )


def test_each_other_answer_belongs_to_the_card_with_its_number():
    response = other_answers_response(None, OTHER_ANSWER)

    assert find_in(response) == {1: OTHER_ANSWER}


def test_a_card_that_the_answer_skips_is_fair():
    response = {"cards": [{"number": "2", "other_answer": OTHER_ANSWER, "unfair": True}]}

    assert find_in(response) == {1: OTHER_ANSWER}


@pytest.mark.parametrize("unfair", [False, None, "true", "yes", 1])
def test_only_a_clear_yes_makes_a_card_suspected(unfair):
    assert find_in(one_other_answer(OTHER_ANSWER, unfair)) == {}


@pytest.mark.parametrize("other_answer", ["none", "None", "None.", "NONE.", "", "   ", None])
def test_an_unfair_card_without_another_answer_is_not_suspected(other_answer):
    assert find_in(one_other_answer(other_answer)) == {}


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"cards": "none"},
        {"cards": ["1"]},
        other_answers_response(None, None, OTHER_ANSWER),
        {"cards": [{"number": 1, "other_answer": "none", "unfair": False}]},
        {"cards": one_other_answer("none", False)["cards"] * 2},
    ],
    ids=["no list", "not a list", "not objects", "a number too high", "a number not as text", "double"],
)
def test_an_answer_that_does_not_fit_the_cards_is_an_llm_error(response):
    with pytest.raises(LLMError):
        find_in(response)


# --- What comes of a suspected question -----------------------------------------------------------


def check(card_maker: FakeProvider, answer_checker: FakeProvider) -> QuestionCheck:
    return check_question(card_maker, answer_checker, "Bakeries", SECTION, card(), OTHER_ANSWER)


def systems(provider: FakeProvider) -> list[str]:
    return [call.system for call in provider.calls]


def test_a_question_is_fair_when_the_other_answer_is_marked_right():
    card_maker = FakeProvider()

    assert check(card_maker, FakeProvider([CORRECT])) == QuestionCheck()
    assert card_maker.calls == []


@pytest.mark.parametrize("grade", [PARTIAL, WRONG], ids=["partial", "wrong"])
def test_an_unfair_question_is_rewritten(grade):
    card_maker = FakeProvider([GOOD_REWRITE, GOOD_ANSWER, NO_OTHER_ANSWERS])

    assert check(card_maker, FakeProvider([grade])) == QuestionCheck(rewritten_card=REWRITTEN_CARD)
    assert systems(card_maker) == [
        REWRITE_SYSTEM_PROMPT,
        ANSWER_CHECK_SYSTEM_PROMPT,
        SUSPECT_SYSTEM_PROMPT,
    ]


def test_the_answer_checker_grades_the_other_answer_and_the_card_maker_does_the_rest():
    card_maker = FakeProvider([GOOD_REWRITE, GOOD_ANSWER, NO_OTHER_ANSWERS])
    answer_checker = FakeProvider([WRONG])

    check(card_maker, answer_checker)

    (grading,) = answer_checker.calls
    assert grading.system == GRADING_SYSTEM_PROMPT
    for text in [card().question, card().answer, card().source_quote, OTHER_ANSWER]:
        assert text in grading.user
    assert GRADING_SYSTEM_PROMPT not in systems(card_maker)


def test_the_rewrite_is_asked_with_the_notes_the_card_and_the_other_answer():
    card_maker = FakeProvider([{"possible": False}])

    check(card_maker, FakeProvider([WRONG]))

    (call,) = card_maker.calls
    assert call.user == (
        f"Title: Bakeries\n\n<notes>\n{SECTION}\n</notes>\n\n"
        "Passage: The bakery did well\n"
        "Question: Why did the bakery do well?\n"
        "Answer: It moved.\n"
        f"Other answer that is right too: {OTHER_ANSWER}"
    )


def test_a_rewrite_that_is_suspected_but_fair_is_kept():
    card_maker = FakeProvider([GOOD_REWRITE, GOOD_ANSWER, other_answers_response("It was by the trains.")])
    answer_checker = FakeProvider([WRONG, CORRECT])

    assert check(card_maker, answer_checker) == QuestionCheck(rewritten_card=REWRITTEN_CARD)
    second_grading = answer_checker.calls[1].user
    assert REWRITTEN_CARD.question in second_grading
    assert "It was by the trains." in second_grading


def test_the_answer_of_a_rewrite_may_be_shortened():
    long_answer = GOOD_REWRITE | {"answer": "It was next to the station, and it had a new oven."}
    extra = {"not_asked": "and it had a new oven", "answers": True, "good": False}
    card_maker = FakeProvider(
        [long_answer, extra, {"answer": "It was next to the station."}, NO_OTHER_ANSWERS]
    )

    assert check(card_maker, FakeProvider([WRONG])) == QuestionCheck(rewritten_card=REWRITTEN_CARD)
    assert SHORTEN_SYSTEM_PROMPT in systems(card_maker)


@pytest.mark.parametrize(
    "card_maker_answers",
    [
        [GOOD_REWRITE | {"possible": False}],
        [GOOD_REWRITE | {"possible": "true"}],
        [GOOD_REWRITE | {"source_quote": "It was the best bakery in town."}],
        [GOOD_REWRITE | {"question": " "}],
        [GOOD_REWRITE, {"not_asked": "nothing", "answers": False, "good": False}],
    ],
    ids=["not possible", "no clear yes", "quote not in the notes", "no question", "answer does not fit"],
)
def test_without_a_rewrite_the_card_is_left_out_with_the_other_answer(card_maker_answers):
    card_maker = FakeProvider(card_maker_answers)

    assert check(card_maker, FakeProvider([WRONG])) == QuestionCheck(other_answer=OTHER_ANSWER)
    assert card_maker.responses == []
    assert len(card_maker.calls) == len(card_maker_answers)


def test_a_rewrite_that_is_unfair_too_leaves_the_card_out_without_a_second_one():
    card_maker = FakeProvider([GOOD_REWRITE, GOOD_ANSWER, other_answers_response("It was by the trains.")])

    result = check(card_maker, FakeProvider([WRONG, PARTIAL]))

    assert result == QuestionCheck(other_answer=OTHER_ANSWER)
    assert systems(card_maker).count(REWRITE_SYSTEM_PROMPT) == 1
    assert len(card_maker.calls) == 3


FAILED = LLMError("Ollama timed out")
SUSPECTED_AGAIN = other_answers_response("It was by the trains.")


@pytest.mark.parametrize(
    ("card_maker_answers", "grades"),
    [
        ([], [FAILED]),
        ([FAILED], [WRONG]),
        ([GOOD_REWRITE, FAILED], [WRONG]),
        ([GOOD_REWRITE, GOOD_ANSWER, FAILED], [WRONG]),
        ([GOOD_REWRITE, GOOD_ANSWER, SUSPECTED_AGAIN], [WRONG, FAILED]),
    ],
    ids=["grade", "rewrite", "answer check", "suspect again", "grade again"],
)
def test_a_failed_request_is_passed_on(card_maker_answers, grades):
    with pytest.raises(LLMError, match="Ollama timed out"):
        check(FakeProvider(card_maker_answers), FakeProvider(grades))


def test_a_failed_request_for_the_suspects_is_passed_on():
    with pytest.raises(LLMError):
        find_in(FAILED)


# --- The prompts ----------------------------------------------------------------------------------


def example_of(system_prompt: str) -> dict:
    return json.loads(system_prompt.split("for example: ")[1])


def test_the_examples_in_the_prompts_fit_their_schemas():
    suspecting = FakeProvider([NO_OTHER_ANSWERS])
    find_other_answers(suspecting, "Bakeries", [card()])
    rewriting = FakeProvider([{"possible": False}])
    check(rewriting, FakeProvider([WRONG]))

    assert_fits_schema(example_of(SUSPECT_SYSTEM_PROMPT), suspecting.calls[0].schema)
    assert_fits_schema(example_of(REWRITE_SYSTEM_PROMPT), rewriting.calls[0].schema)
    item_schema = suspecting.calls[0].schema["properties"]["cards"]["items"]
    assert list(item_schema["properties"]) == ["number", "other_answer", "unfair"]
    assert list(rewriting.calls[0].schema["properties"]) == [
        "possible",
        "question",
        "answer",
        "source_quote",
    ]
