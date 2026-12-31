"""Tests for quiz/llm/ai_chosen.py: the request for facts from the internet, and which cards are kept."""

import json

import pytest

from quiz.cards.checks import validate_ai_chosen_card
from quiz.llm.ai_chosen import SUGGEST_SYSTEM_PROMPT, suggest_cards, suggest_schema
from quiz.llm.anthropic import WEB_SEARCH_TOOL
from quiz.llm.base import LLMError, SearchedAnswer
from quiz.llm.fake import FakeProvider
from tests.raw_cards import PAGE, PAGE_TITLES, ai_chosen_card

KNOWN_QUESTIONS = ["Where was garum made?", "Who ate lying down?"]


def searcher_answering(*raw_cards: object) -> FakeProvider:
    return FakeProvider([SearchedAnswer({"cards": list(raw_cards)}, PAGE_TITLES)])


def suggest(searcher: FakeProvider, count: int = 5) -> list:
    return suggest_cards(searcher, "Roman food", KNOWN_QUESTIONS, count).cards


def test_one_search_is_made_with_the_title_and_the_questions_that_are_known():
    searcher = searcher_answering(ai_chosen_card())

    [card] = suggest(searcher, count=3)

    assert card == validate_ai_chosen_card(ai_chosen_card(), PAGE_TITLES)
    [call] = searcher.calls
    assert call.searched
    assert call.system == SUGGEST_SYSTEM_PROMPT
    assert call.schema == suggest_schema(3)
    assert call.user == (
        "Title: Roman food\n"
        "\n"
        "Questions the reader already has:\n"
        "<questions>\n"
        "Where was garum made?\n"
        "Who ate lying down?\n"
        "</questions>\n"
        "\n"
        "Make at most 3 cards."
    )


def test_a_card_that_is_not_complete_is_dropped(caplog):
    made_up_page = ai_chosen_card(question="Made up?", page_url="https://example.com/made-up")
    searcher = searcher_answering(made_up_page, ai_chosen_card())

    with caplog.at_level("INFO"):
        cards = suggest(searcher)

    assert [card.web_url for card in cards] == [PAGE]
    assert "Made up?" in caplog.text
    assert len(searcher.calls) == 1


def test_only_refused_cards_are_an_error_and_no_second_request_is_made():
    searcher = searcher_answering(ai_chosen_card(choices=[]), "not a card")

    with pytest.raises(LLMError, match="complete"):
        suggest(searcher)

    assert len(searcher.calls) == 1


def test_no_cards_at_all_are_not_an_error():
    assert suggest(searcher_answering()) == []


def test_an_answer_without_a_list_of_cards_is_an_error():
    searcher = FakeProvider([SearchedAnswer({"cards": "none"}, PAGE_TITLES)])

    with pytest.raises(LLMError, match="no list of cards"):
        suggest(searcher)


def test_never_more_cards_than_asked_for():
    raw_cards = [ai_chosen_card(question=f"Question {number}?") for number in range(7)]

    cards = suggest(searcher_answering(*raw_cards), count=2)

    assert [card.question for card in cards] == ["Question 0?", "Question 1?"]


def test_the_prompt_names_the_number_of_searches_that_the_request_allows():
    assert f"search the web at most {WEB_SEARCH_TOOL['max_uses']} times" in SUGGEST_SYSTEM_PROMPT


def test_the_prompt_asks_for_a_search_also_when_nothing_new_is_expected():
    # An answer without a search has no pages, so it is told as a failure, and each tap costs again.
    assert "Always search at least once before you answer, also when you expect nothing new." in (
        " ".join(SUGGEST_SYSTEM_PROMPT.split())
    )


def test_the_example_in_the_prompt_passes_the_check():
    example = SUGGEST_SYSTEM_PROMPT.split("Good:\n")[1]
    [raw_card] = json.loads(example)["cards"]

    card = validate_ai_chosen_card(raw_card, {raw_card["page_url"]: "Cura annonae"})

    assert card.answer == "With grain shipped in from provinces overseas"


@pytest.mark.parametrize(
    "raw_cards, any_refused",
    [
        ([], False),
        ([ai_chosen_card()], False),
        ([ai_chosen_card(), ai_chosen_card(question="Made up?", page_url="https://example.com/no")], True),
    ],
    ids=["no cards", "all complete", "one refused"],
)
def test_it_says_whether_a_card_was_refused(raw_cards, any_refused):
    searcher = searcher_answering(*raw_cards)

    assert suggest_cards(searcher, "Roman food", KNOWN_QUESTIONS, 5).any_refused is any_refused
