"""Tests for quiz/llm/card_requests.py: what is asked of the model, and what comes back."""

import copy
import logging
from itertools import chain

import pytest

from quiz.llm.base import LLMError
from quiz.llm.card_prompts import GENERATION_PROMPT
from quiz.llm.card_requests import generate_cards, generate_comparison, generate_special_card
from quiz.llm.fake import FakeProvider
from quiz.question_types.compare_topics import COMPARISON_PROMPT
from quiz.question_types.free_text import (
    ANSWER_CHECK_SCHEMA,
    ANSWER_CHECK_SYSTEM_PROMPT,
    SHORTEN_SCHEMA,
    SHORTEN_SYSTEM_PROMPT,
    shorten_answer,
)
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import SPECIAL_KINDS, TYPES_BY_KIND
from tests.raw_cards import (
    ASSYRIA,
    COMPARISON,
    GOOD_ANSWER,
    GOOD_CHOICES,
    GOOD_PUZZLE,
    OTHER_SECTION,
    SECTION,
    SPECIAL_CARDS,
    free_text,
    multiple_choice,
    special_card,
)


def all_cards(provider, topic_title: str, section: str) -> list:
    """Everything generate_cards yields, as one list."""
    return list(chain.from_iterable(generate_cards(provider, topic_title, section)))


# --- generate_cards ---


def test_returns_grounded_cards_and_sends_section_in_prompt():
    provider = FakeProvider([{"cards": [free_text(), multiple_choice(GOOD_CHOICES)]}, GOOD_ANSWER])

    cards = all_cards(provider, "Meditations", SECTION)

    assert [card.kind for card in cards] == ["multiple_choice", "free_text"]
    assert cards[0].choices == GOOD_CHOICES
    assert cards[1].choices is None
    assert [card.content for card in cards] == [None, None]
    call = provider.calls[0]
    assert call.user.startswith("Title: Meditations\n")
    assert SECTION in call.user
    assert call.schema == GENERATION_PROMPT.schema


def test_the_first_section_is_sent_without_a_section_before_it():
    provider = FakeProvider([{"cards": []}])

    all_cards(provider, "Meditations", SECTION)

    assert provider.calls[0].user == (
        f"Title: Meditations\n\nNotes:\n<section>\n{SECTION}\n</section>\n\n"
        "Make the card or cards for these notes."
    )


def test_the_section_before_is_sent_to_say_who_the_notes_are_about():
    provider = FakeProvider([{"cards": []}])

    list(generate_cards(provider, "Meditations", SECTION, OTHER_SECTION))

    assert provider.calls[0].user == (
        "Title: Meditations\n\n"
        "The notes just before these, only to know who or what these notes are about. "
        "Make no cards about them:\n"
        f"<before>\n{OTHER_SECTION}\n</before>\n\n"
        f"Notes:\n<section>\n{SECTION}\n</section>\n\n"
        "Make the card or cards for these notes."
    )


def test_drops_a_card_about_the_section_before():
    about_the_section_before = free_text(quote="Rome gave conquered peoples citizenship")
    provider = FakeProvider([{"cards": [about_the_section_before]}])

    assert list(generate_cards(provider, "Meditations", SECTION, OTHER_SECTION)) == [[]]
    assert len(provider.calls) == 1


def test_drops_card_whose_quote_is_not_in_section():
    invented = free_text(quote="Virtue is the only good, said Zeno of Citium.")
    provider = FakeProvider([{"cards": [invented, free_text()]}, GOOD_ANSWER])

    cards = all_cards(provider, "Meditations", SECTION)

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

    assert all_cards(provider, "Meditations", SECTION) == []


def test_drops_malformed_cards_without_failing():
    unknown_kind = free_text() | {"kind": "essay"}
    no_question = free_text() | {"question": "  "}
    cards_of_the_llm = ["not a dict", unknown_kind, no_question, free_text()]
    provider = FakeProvider([{"cards": cards_of_the_llm}, GOOD_ANSWER])

    cards = all_cards(provider, "Meditations", SECTION)

    assert len(cards) == 1


def test_an_empty_list_of_cards_gives_no_cards():
    provider = FakeProvider([{"cards": []}] * 3)

    assert all_cards(provider, "Meditations", SECTION) == []
    assert generate_special_card(provider, Kind.ORDER_EVENTS, "Meditations", SECTION) is None
    assert generate_comparison(provider, "Meditations", SECTION, "Rome", OTHER_SECTION) is None


@pytest.mark.parametrize("response", [{"something": "else"}, {"cards": None}, {"cards": "none"}])
def test_an_answer_without_a_list_of_cards_is_an_error(response):
    provider = FakeProvider([response] * 3)

    with pytest.raises(LLMError, match="no list of cards"):
        all_cards(provider, "Meditations", SECTION)
    with pytest.raises(LLMError, match="no list of cards"):
        generate_special_card(provider, Kind.ORDER_EVENTS, "Meditations", SECTION)
    with pytest.raises(LLMError, match="no list of cards"):
        generate_comparison(provider, "Meditations", SECTION, "Rome", OTHER_SECTION)


def test_llm_error_is_passed_on():
    provider = FakeProvider([LLMError("down"), LLMError("down"), LLMError("down")])

    with pytest.raises(LLMError):
        all_cards(provider, "Meditations", SECTION)
    with pytest.raises(LLMError):
        generate_special_card(provider, Kind.WHO_AM_I, "Meditations", SECTION)
    with pytest.raises(LLMError):
        generate_comparison(provider, "Meditations", SECTION, "Rome", OTHER_SECTION)


# --- The second check of a free-text card ---


def test_a_free_text_card_is_kept_when_the_llm_finds_its_answer_good():
    provider = FakeProvider([{"cards": [free_text()]}, GOOD_ANSWER])

    (card,) = all_cards(provider, "Meditations", SECTION)

    assert card.answer == free_text()["answer"]
    check = provider.calls[1]
    assert check.system == ANSWER_CHECK_SYSTEM_PROMPT
    assert check.schema == ANSWER_CHECK_SCHEMA
    # Without the notes: with them in view, the model finds everything in the same sentence fitting.
    assert check.user == (
        "Question: Where does our disturbance come from?\n"
        "Answer: From our own judgements about things.\n\n"
        "Check this card."
    )


def test_the_llm_decides_about_a_free_text_answer_after_it_has_thought():
    assert list(ANSWER_CHECK_SCHEMA["properties"]) == ["not_asked", "answers", "good"]
    assert ANSWER_CHECK_SCHEMA["required"] == ["not_asked", "answers", "good"]


@pytest.mark.parametrize(
    "verdict, problem",
    [
        ({"not_asked": "Nothing.", "answers": False, "good": False}, "does not answer the question"),
        (
            {"not_asked": "the harm is gone", "answers": False, "good": False},
            "not asked for: the harm is gone; does not answer the question",
        ),
        ({"not_asked": "the harm is gone", "good": False}, "not asked for: the harm is gone; "),
        ({"not_asked": "harm", "answers": "true", "good": False}, "not asked for: harm"),
        ({"not_asked": "nothing", "answers": True}, "no clear yes"),
        ({"not_asked": " - ", "answers": True, "good": False}, "no clear yes"),
        ({"not_asked": "None.", "answers": True, "good": False}, "no clear yes"),
        ({"not_asked": "nothing", "answers": False, "good": True}, "does not answer the question"),
        ({"not_asked": None, "answers": True, "good": False}, "no clear yes"),
        ({"answers": True, "good": False}, "no clear yes"),
        ({"not_asked": "nothing", "answers": True, "good": "true"}, "no clear yes"),
        ({"not_asked": "nothing", "answers": True, "good": 1}, "no clear yes"),
        ({}, "does not answer the question"),
    ],
)
def test_a_free_text_card_is_dropped_when_there_is_nothing_to_leave_out(verdict, problem, caplog):
    caplog.set_level(logging.INFO)
    provider = FakeProvider([{"cards": [free_text()]}, verdict])

    assert all_cards(provider, "Meditations", SECTION) == []

    assert len(provider.calls) == 2
    (message,) = caplog.messages
    assert message.startswith(f"Dropped card (answer does not fit: {problem}")


# --- Shortening an answer that holds more than was asked for ---

SOMETHING_EXTRA = {"not_asked": "not from things", "answers": True, "good": False}
# An answer that can be shortened: what was not asked for is a part after a comma.
LONG_ANSWER = "From our own judgements, not from things themselves."


def long_free_text() -> dict:
    return free_text() | {"answer": LONG_ANSWER}


def test_an_answer_with_something_extra_is_shortened(caplog):
    caplog.set_level(logging.INFO)
    shorter = {"answer": " From our own\njudgements. "}
    provider = FakeProvider([{"cards": [long_free_text()]}, SOMETHING_EXTRA, shorter])

    (card,) = all_cards(provider, "Meditations", SECTION)

    assert card.answer == "From our own judgements."
    assert card.question == free_text()["question"]
    assert card.source_quote == free_text()["source_quote"]
    request = provider.calls[2]
    assert request.system == SHORTEN_SYSTEM_PROMPT
    assert request.schema == SHORTEN_SCHEMA
    assert request.user == (
        "Question: Where does our disturbance come from?\n"
        "Answer: From our own judgements, not from things themselves.\n"
        "Leave out: not from things"
    )
    (message,) = caplog.messages
    assert message == (
        "Shortened the answer of a card from 'From our own judgements, not from things themselves.' "
        "to 'From our own judgements.'"
    )


def test_something_extra_is_left_out_also_when_the_llm_says_the_card_is_good():
    """Such a reply contradicts itself, so its "good" is not trusted."""
    contradiction = SOMETHING_EXTRA | {"good": True}
    shorter = {"answer": "From our own judgements."}
    provider = FakeProvider([{"cards": [long_free_text()]}, contradiction, shorter])

    (card,) = all_cards(provider, "Meditations", SECTION)

    assert card.answer == "From our own judgements."


@pytest.mark.parametrize("nothing", ["nothing", "Nothing.", "none", "None.", "n/a", "N/A", ""])
def test_a_good_card_stays_as_it_is_however_the_llm_says_that_nothing_is_extra(nothing):
    verdict = {"not_asked": nothing, "answers": True, "good": True}
    provider = FakeProvider([{"cards": [free_text()]}, verdict])

    (card,) = all_cards(provider, "Meditations", SECTION)

    assert card.answer == free_text()["answer"]
    assert len(provider.calls) == 2


def test_a_shorter_answer_may_differ_in_case_and_punctuation():
    shorter = {"answer": "from our own judgements!"}
    provider = FakeProvider([{"cards": [long_free_text()]}, SOMETHING_EXTRA, shorter])

    (card,) = all_cards(provider, "Meditations", SECTION)

    assert card.answer == "from our own judgements!"


@pytest.mark.parametrize(
    "response",
    [{}, {"answer": None}, {"answer": ["From our own judgements."]}, {"answer": "From our judgements."}],
)
def test_a_card_keeps_its_whole_answer_when_there_is_no_clean_cut(response, caplog):
    caplog.set_level(logging.INFO)
    provider = FakeProvider([{"cards": [long_free_text()]}, SOMETHING_EXTRA, response])

    (card,) = all_cards(provider, "Meditations", SECTION)

    assert card.answer == LONG_ANSWER
    (message,) = caplog.messages
    assert message.startswith(
        "Kept the whole answer of a card (not asked for: not from things, but no clean cut): "
    )


def shortened(answer: str, reply: str) -> str | None:
    provider = FakeProvider([{"answer": reply}])
    return shorten_answer(provider, "What happened?", answer, "the rest")


@pytest.mark.parametrize(
    "answer, shorter",
    [
        # From a comma, a semicolon or "and" to the end.
        ("The oven broke twice, which cost a week of sales.", "The oven broke twice."),
        ("The bridge was closed; a ferry took over.", "The bridge was closed."),
        ("The baker raised the price and hired a helper.", "The baker raised the price."),
        ("The baker raised the price, and hired a helper.", "The baker raised the price."),
        # From a comma to the next one.
        ("The mayor, tired of the noise, closed the square.", "The mayor closed the square."),
        ("The mayor, tired of the noise, closed the square.", "The mayor, closed the square."),
        # The words that are left can be matched with the answer in more than one way.
        ("She grew beans, and peas, and leeks.", "She grew beans, and leeks."),
        # A comma in quote marks still ends its part.
        ('He fixed it, "for good," the same day.', "He fixed it the same day."),
        ("The fair drew 10,000 people, more than ever.", "The fair drew 10,000 people."),
    ],
)
def test_an_answer_is_shortened_by_a_clean_cut(answer, shorter):
    assert shortened(answer, shorter) == shorter


@pytest.mark.parametrize(
    "answer, shorter",
    [
        # No comma and no "and" where the cut starts.
        ("The town had quarrels with several mill owners.", "The town had quarrels."),
        ("The fair drew 10,000 people.", "The fair drew 10."),
        ("The band played rock-and-roll.", "The band played rock."),
        # A piece from the middle that does not end at a comma.
        ("The old miller and the baker both retired.", "The old miller retired."),
        ("The mill closed, the baker left town.", "The mill closed town."),
        # More than up to the next comma.
        ("The mill, built of stone, painted white, burned down.", "The mill burned down."),
        # The start left out.
        ("After the flood, the mill closed.", "The mill closed."),
        ("Bread and butter sold well.", "Butter sold well."),
        # Not a shorter answer with only words left out.
        ("The oven broke, twice.", "The oven broke, twice."),
        ("The oven broke, twice.", "the oven broke twice"),
        ("The oven broke, twice.", "The stove broke."),
        ("The oven broke, twice.", "Broke the oven."),
        ("The oven broke, twice.", "The oven broke, twice, and then again."),
        ("The oven broke, twice.", ""),
        ("The oven broke, twice.", "  "),
        ("The oven broke, twice.", "..."),
        # Past the end of a sentence.
        (
            "Steering a ship takes knowledge, so nobody would put it to a vote. He thought the same of "
            "ruling a state.",
            "Steering a ship takes knowledge.",
        ),
        # Nor to the end of a sentence in the middle of the answer.
        (
            "Steering a ship takes knowledge, so nobody would put it to a vote. He thought the same of "
            "ruling a state.",
            "Steering a ship takes knowledge. He thought the same of ruling a state.",
        ),
        ("The oven broke, so we closed! Trade fell.", "The oven broke."),
        ("The oven broke, can you believe it? Trade fell.", "The oven broke."),
        ("The mill closed. And the baker left town.", "The mill closed."),
        ("The oven broke, so we closed… Trade fell.", "The oven broke."),
        # A full stop of an abbreviation counts too: better a whole answer than a spoiled one.
        ("The city fell, sacked by raiders c. 1050.", "The city fell 1050."),
        ("The city fell, sacked by raiders approx. 1050.", "The city fell 1050."),
        ("The shrine was rebuilt, as told by St. Peter.", "The shrine was rebuilt Peter."),
        # So this good cut is refused.
        ("The city fell, sacked by raiders c. 1050.", "The city fell."),
    ],
)
def test_an_answer_is_not_shortened_without_a_clean_cut(answer, shorter):
    assert shortened(answer, shorter) is None


def test_a_failed_request_to_shorten_is_passed_on():
    cards_of_the_llm = [multiple_choice(GOOD_CHOICES), free_text()]
    provider = FakeProvider([{"cards": cards_of_the_llm}, SOMETHING_EXTRA, LLMError("down")])
    batches = []

    with pytest.raises(LLMError):
        for ready_cards in generate_cards(provider, "Meditations", SECTION):
            batches.append(ready_cards)

    assert [[card.kind for card in batch] for batch in batches] == [["multiple_choice"]]


def test_only_free_text_cards_are_judged_each_on_its_own():
    second = free_text() | {"question": "What is left when the judgement is removed?"}
    cards_of_the_llm = [free_text(), multiple_choice(GOOD_CHOICES), second]
    bad = {"not_asked": "nothing", "answers": False, "good": False}
    provider = FakeProvider([{"cards": cards_of_the_llm}, bad, GOOD_ANSWER])

    cards = all_cards(provider, "Meditations", SECTION)

    assert [card.kind for card in cards] == ["multiple_choice", "free_text"]
    assert cards[1].question == second["question"]
    assert len(provider.calls) == 3


def test_a_free_text_card_that_fails_the_apps_own_checks_is_not_sent_to_the_llm():
    invented = free_text(quote="Virtue is the only good, said Zeno of Citium.")
    provider = FakeProvider([{"cards": [invented]}])

    assert all_cards(provider, "Meditations", SECTION) == []
    assert len(provider.calls) == 1


def test_cards_are_yielded_as_soon_as_they_are_ready():
    """So that a failing check can't lose the cards that are ready before it."""
    cards_of_the_llm = [free_text(), multiple_choice(GOOD_CHOICES), free_text(), free_text()]
    bad = {"not_asked": "nothing", "answers": False, "good": False}
    provider = FakeProvider([{"cards": cards_of_the_llm}, GOOD_ANSWER, bad, LLMError("down")])
    batches = []

    with pytest.raises(LLMError):
        for ready_cards in generate_cards(provider, "Meditations", SECTION):
            batches.append(ready_cards)

    # One list after every request that worked, also an empty one.
    assert [[card.kind for card in batch] for batch in batches] == [["multiple_choice"], ["free_text"], []]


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
