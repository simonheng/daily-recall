"""Tests for quiz/cards/checks.py: which cards are kept, and why the others are not."""

from collections.abc import Callable, Iterator
from itertools import cycle, islice

import pytest

from quiz.cards.checks import (
    AiChosenCard,
    InvalidCardError,
    validate_ai_chosen_card,
    validate_generated_card,
)
from quiz.models import Card
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import TYPES_BY_KIND, load_content
from tests.factories import CONTENT_EXAMPLES
from tests.raw_cards import (
    ASSYRIA,
    COMPARISON,
    GOOD_CHOICES,
    OTHER_SECTION,
    PAGE,
    PAGE_TITLES,
    SECTION,
    SPECIAL_CARDS,
    TIMELINE_CARD,
    ai_chosen_card,
    free_text,
    multiple_choice,
    special_card,
)

# Made by the app from two timelines, so no prompt asks for it.
SAME_TIME_CARD = {
    "kind": Kind.SAME_TIME,
    "question": "France: who ruled around the time of Henry VIII?",
    "content": CONTENT_EXAMPLES[Kind.SAME_TIME],
}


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


# Long sentences, so that a quote with one wrong word is still close enough.
LONG_NOTES = """Tiglath-Pileser III reformed the whole army of Assyria and its provinces in the year 745 BC.
After him Sargon II took the rich city of Samaria and led very many of its people away.
Then Sennacherib made the old city of Nineveh the new capital of his large empire.
In the end the Medes and the Babylonians destroyed the strong walls of Nineveh in 612 BC."""
LONG_OTHER_NOTES = "Rome gave very many of the conquered peoples its citizenship, and that made it last."

# The types with quotes. The passage of spot the mistake must have the words of the notes, see below.
QUOTING_KINDS = [kind for kind in Kind if kind != Kind.SPOT_MISTAKE]


def with_other_quotes(value: object, quotes: Iterator[str], other_quote: str, field: str = "") -> object:
    """The raw card with `quotes` in place of its own, one after the other."""
    if isinstance(value, dict):
        return {key: with_other_quotes(item, quotes, other_quote, key) for key, item in value.items()}
    if isinstance(value, list):
        return [with_other_quotes(item, quotes, other_quote, field) for item in value]
    if field == "other_quote":
        return other_quote
    return next(quotes) if field in {"quote", "source_quote"} else value


def quoting_card(kind: str, change: Callable[[str], str]) -> tuple[object, list[str], str]:
    """A card of this kind that quotes the long notes, each quote changed. With the sentences it quotes."""
    valid_cards = {
        Kind.FREE_TEXT: free_text(),
        Kind.MULTIPLE_CHOICE: multiple_choice(GOOD_CHOICES),
        Kind.COMPARE_TOPICS: COMPARISON | {"kind": kind},
        Kind.TIMELINE_ORDER: TIMELINE_CARD,
        Kind.SAME_TIME: SAME_TIME_CARD,
    }
    raw_card = valid_cards.get(kind) or special_card(kind)
    sentences = LONG_NOTES.splitlines()
    card = with_other_quotes(raw_card, map(change, cycle(sentences)), change(LONG_OTHER_NOTES))
    content = card.get("content", {})
    item_lists = [
        content[name] for name in ["events", "pairs", "things", "statements", "clues"] if name in content
    ]
    items = item_lists[0] if item_lists else []
    return card, list(islice(cycle(sentences), len(items) or 1)), LONG_OTHER_NOTES


@pytest.mark.parametrize("kind", QUOTING_KINDS)
def test_a_card_gets_the_sentence_of_the_notes_for_a_quote_with_another_word(kind):
    raw_card, sentences, other_sentence = quoting_card(kind, lambda text: text.replace(" of ", " in ", 1))

    check = validate_generated_card(raw_card, LONG_NOTES, LONG_OTHER_NOTES)

    assert check.problem == ""
    assert check.card.source_quote.splitlines() == sentences
    content = load_content(Card(kind=kind, content=check.card.content))
    assert content.quotes() in (sentences, [])
    if kind == Kind.COMPARE_TOPICS:
        assert content.other_quote == other_sentence


@pytest.mark.parametrize("kind", QUOTING_KINDS)
def test_a_quote_with_the_words_of_the_notes_is_stored_as_written(kind):
    raw_card, sentences, other_sentence = quoting_card(kind, str.upper)

    card = validate_generated_card(raw_card, LONG_NOTES, LONG_OTHER_NOTES).card

    assert card.source_quote.splitlines() == [sentence.upper() for sentence in sentences]
    if kind == Kind.COMPARE_TOPICS:
        assert card.content["other_quote"] == other_sentence.upper()


@pytest.mark.parametrize(
    "notes, passage, original_phrase",
    [
        ("The king’s city was Nineveh.", "The king's city was Nineveh.", "king's city"),
        ("The poor got land.", "the poor got land.", "the poor"),
        ("He said: reason rules, and reason judges.", "Reason rules, and reason judges.", "Reason"),
    ],
)
def test_a_passage_with_a_mistake_stays_as_the_model_wrote_it(notes, passage, original_phrase):
    content = {"passage": passage, "original_phrase": original_phrase, "wrong_phrase": "something else"}

    check = validate_generated_card({"kind": Kind.SPOT_MISTAKE, "content": content}, notes)

    assert check.problem == ""
    assert check.card.content == content
    assert check.card.source_quote == passage


@pytest.mark.parametrize(
    "answer, choice",
    [
        ("Our judgements.", "Our judgements"),
        ("Our judgements", "Our judgements."),
        ("our JUDGEMENTS", "Our judgements"),
    ],
)
def test_the_answer_is_stored_as_the_choice_it_means(answer, choice):
    choices = [choice, "Other people", "Bad luck", "The gods"]

    check = validate_generated_card(multiple_choice(choices, answer), SECTION)

    assert check.problem == ""
    # The app compares the tapped choice with the answer.
    assert check.card.answer == choice
    assert check.card.choices == choices


@pytest.mark.parametrize("twin", ["Other people.", "OTHER PEOPLE", "other people.", "."])
def test_choices_must_differ_in_more_than_case_and_a_full_stop(twin):
    choices = ["Our judgements", "Other people", twin, "The gods"]

    check = validate_generated_card(multiple_choice(choices), SECTION)

    assert check.problem == "multiple choice needs exactly 4 different choices"


def test_an_answer_with_other_words_than_every_choice_is_refused():
    check = validate_generated_card(multiple_choice(GOOD_CHOICES, "Our judgements?"), SECTION)

    assert check.problem == "the answer is not one of the choices"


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

    assert validate_generated_card(raw_card, ASSYRIA).problem == "a match contains the name of an item"


def test_a_match_must_not_contain_another_item():
    raw_card = special_card(Kind.MATCH_PAIRS)
    raw_card["content"]["pairs"][2]["right"] = "Followed Sargon II"

    assert validate_generated_card(raw_card, ASSYRIA).problem == "a match contains the name of an item"


@pytest.mark.parametrize(
    "whens, problem",
    [
        (["in 745 BC", "After him", "Then"], ""),
        (["in 745 BC", "in 722 BC", "Then"], "the notes don't say when an event happened"),
        (["in 745 BC", "in 745 BC", "Then"], "two events happened at the same date"),
    ],
)
def test_the_events_of_a_new_card_happen_when_the_notes_say(whens, problem):
    raw_card = special_card(Kind.ORDER_EVENTS)
    for event, when in zip(raw_card["content"]["events"], whens, strict=True):
        event["when"] = when

    assert validate_generated_card(raw_card, ASSYRIA).problem == problem


@pytest.mark.parametrize(
    "kind, extra_fields",
    [
        (Kind.MATCH_PAIRS, {"items_are": "king", "matches_are": "his deed"}),
        (Kind.SORT_GROUPS, {"groups_are": "time"}),
        (Kind.ORDER_EVENTS, {}),
    ],
)
def test_the_fields_that_only_make_the_model_think_are_not_kept(kind, extra_fields):
    raw_card = special_card(kind) | extra_fields
    if kind == Kind.ORDER_EVENTS:
        raw_card["content"]["events"][0]["when"] = "in 745 BC"

    card = validate_generated_card(raw_card, ASSYRIA).card

    # The same as for a card without them, as saved before or written by hand.
    assert card == validate_generated_card(special_card(kind), ASSYRIA).card
    assert card.content == SPECIAL_CARDS[kind]["content"]


ODD_VALUES = [None, 7, True, "", [], {}, [None], [[]], [{}], {"events": None}, {"clues": [1, 2, 3]}]


@pytest.mark.parametrize("odd_value", ODD_VALUES)
@pytest.mark.parametrize("kind", list(Kind))
def test_odd_llm_output_never_raises(kind, odd_value):
    valid_cards = {
        Kind.FREE_TEXT: free_text(),
        Kind.MULTIPLE_CHOICE: multiple_choice(GOOD_CHOICES),
        Kind.COMPARE_TOPICS: COMPARISON | {"kind": kind},
        Kind.TIMELINE_ORDER: TIMELINE_CARD,
        Kind.SAME_TIME: SAME_TIME_CARD,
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


# --- AI-chosen cards: facts from the internet ------------------------------------------------------------


def test_an_ai_chosen_card_gets_the_address_and_the_title_of_the_page_that_the_search_found():
    raw_card = ai_chosen_card(answer="tomatoes.", page_title="What the model calls it", source_quote="x")

    card = validate_ai_chosen_card(raw_card, PAGE_TITLES)

    assert card == AiChosenCard(
        question="Which of these did cooks in ancient Rome not have?",
        answer="Tomatoes",
        choices=["Olive oil", "Garlic", "Tomatoes", "Cheese"],
        explanation="Tomatoes come from the Americas.",
        web_url=PAGE,
        web_title="Tomato - Wikipedia",
    )


@pytest.mark.parametrize(
    "raw_card, problem",
    [
        (ai_chosen_card(choices=["Garlic", "Tomatoes", "Cheese"]), "exactly 4 different choices"),
        (ai_chosen_card(choices="Tomatoes"), "exactly 4 different choices"),
        (ai_chosen_card(answer="Potatoes"), "not one of the choices"),
        (ai_chosen_card(question=" "), "the question is missing"),
        (ai_chosen_card(explanation=""), "the explanation is missing"),
        (ai_chosen_card(page_url=None), "the page_url is missing"),
        (ai_chosen_card(page_url="https://en.wikipedia.org/wiki/Potato"), "not one that the search found"),
        (ai_chosen_card(page_url=PAGE + "/"), "not one that the search found"),
        (ai_chosen_card(page_url=PAGE.upper()), "not one that the search found"),
        (None, "not a JSON object"),
        ("Tomatoes", "not a JSON object"),
        ([ai_chosen_card()], "not a JSON object"),
    ],
)
def test_an_incomplete_ai_chosen_card_is_refused(raw_card, problem):
    with pytest.raises(InvalidCardError, match=problem):
        validate_ai_chosen_card(raw_card, PAGE_TITLES)


@pytest.mark.parametrize(
    "address", ["javascript:alert(1)", "ftp://example.com/tomato", "data:text/html,x", "example.com"]
)
def test_an_address_that_is_no_web_page_is_refused_even_when_it_was_found(address):
    with pytest.raises(InvalidCardError, match="http"):
        validate_ai_chosen_card(ai_chosen_card(page_url=address), {address: "Tomato"})


def test_a_page_with_http_is_fine_and_may_have_no_title():
    address = "http://example.com/tomato"

    card = validate_ai_chosen_card(ai_chosen_card(page_url=address), {address: ""})

    assert (card.web_url, card.web_title) == (address, "")


def test_a_card_from_the_notes_still_needs_a_quote():
    check = validate_generated_card(
        multiple_choice(GOOD_CHOICES) | {"source_quote": "", "page_url": PAGE}, SECTION
    )

    assert check.card is None
    assert "the source_quote is missing" in check.problem
