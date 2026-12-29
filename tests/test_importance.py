"""Which normal cards are about small details: the request to the card maker and how its answer is read."""

import json

import pytest

from quiz.cards.checks import GeneratedCard
from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.llm.importance import IMPORTANCE_SYSTEM_PROMPT, find_minor_cards
from quiz.question_types.kinds import Kind
from tests.raw_cards import importance_answer


def card(question: str = "What did Ashur live from?", answer: str = "Trade.") -> GeneratedCard:
    return GeneratedCard(
        Kind.FREE_TEXT, question, answer, choices=None, source_quote="Ashur lived from trade"
    )


def find_in(answer: dict, card_count: int = 3) -> dict[int, str]:
    return find_minor_cards(FakeProvider([answer]), "Assyria", [card() for _ in range(card_count)])


def test_the_request_has_the_title_and_every_question_with_its_answer_on_a_line_of_its_own():
    provider = FakeProvider([importance_answer("2", "3")])
    cards = [card("Who took\nNineveh?", "The Medes\r\nand the Babylonians."), card()]

    find_minor_cards(provider, "Assyria", cards)

    (call,) = provider.calls
    assert call.system == IMPORTANCE_SYSTEM_PROMPT
    assert call.user == (
        "Title: Assyria\n\n<cards>\n"
        "1. Who took Nineveh? -> The Medes and the Babylonians.\n"
        "2. What did Ashur live from? -> Trade.\n"
        "</cards>"
    )


def test_only_the_cards_rated_1_are_given_with_their_reason():
    answer = {
        "cards": [
            {"number": "1", "reason": "Explains much.", "rating": "3"},
            {"number": "2", "reason": "Only a number.", "rating": "1"},
            {"number": "3", "reason": "Good to know.", "rating": "2"},
        ]
    }

    assert find_in(answer) == {1: "Only a number."}


def test_the_cards_may_be_rated_in_any_order():
    answer = importance_answer("2", "1", "1")
    answer["cards"].reverse()

    assert sorted(find_in(answer)) == [1, 2]


@pytest.mark.parametrize("rating", ["0", "5", "", " 1", 1, None, ["1"]])
def test_anything_but_the_text_1_is_not_minor(rating):
    assert find_in({"cards": [{"number": "1", "reason": "Why.", "rating": rating}]}) == {}


def test_a_skipped_card_and_a_missing_rating_are_not_minor():
    assert find_in({"cards": [{"number": "2", "reason": "No rating."}]}) == {}
    assert find_in({"cards": []}) == {}


def test_a_missing_reason_does_not_matter():
    assert find_in({"cards": [{"number": "3", "rating": "1"}]}) == {2: ""}


@pytest.mark.parametrize(
    "numbers", [["0"], ["4"], ["2", "3", "4"], ["1", "1"], ["one"], [1], [["1"]], [None]]
)
def test_numbers_that_do_not_fit_the_cards_spoil_the_whole_answer(numbers):
    answer = {"cards": [{"number": number, "reason": "Why.", "rating": "1"} for number in numbers]}

    with pytest.raises(LLMError):
        find_in(answer)


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"cards": None},
        {"cards": "1"},
        {"cards": {"number": "1", "rating": "1"}},
        {"cards": ["1"]},
        {"cards": [None]},
        {"cards": [["1", "1"]]},
        {"cards": [{"rating": "1"}]},
        {"cards": [{}]},
    ],
)
def test_an_answer_of_a_wrong_form_is_an_llm_error(answer):
    with pytest.raises(LLMError):
        find_in(answer)


def test_a_failing_llm_is_an_llm_error():
    with pytest.raises(LLMError):
        find_minor_cards(FakeProvider([LLMError("Ollama timed out")]), "Assyria", [card()])


def test_the_example_answer_in_the_prompt_fits_the_schema():
    provider = FakeProvider([{"cards": []}])
    find_minor_cards(provider, "Assyria", [card()])
    item_schema = provider.calls[0].schema["properties"]["cards"]["items"]
    example = json.loads(IMPORTANCE_SYSTEM_PROMPT.split("for example: ")[1])

    (item,) = example["cards"]
    # The model writes in this order, so the reason comes before the rating.
    assert list(item) == list(item_schema["properties"]) == ["number", "reason", "rating"]
    assert item["number"] in item_schema["properties"]["number"]["enum"]
    assert item["rating"] in item_schema["properties"]["rating"]["enum"]
