from datetime import UTC, datetime

import pytest

from quiz.cards.search import MAX_FOUND_CARDS, search_cards
from quiz.question_types.kinds import Kind
from tests.factories import make_ai_chosen_card, make_card, make_example_card, make_source, make_topic


def found_questions(db, search: str) -> list[str]:
    result = search_cards(db, search)
    return [found.card.question for found in result.cards]


def add_card(db, **card_fields):
    return make_card(db, make_source(db, make_topic(db)), **card_fields)


@pytest.mark.parametrize(
    ("kind", "word"),
    [
        (Kind.FREE_TEXT, "disturbance"),  # the question
        (Kind.FREE_TEXT, "judgements"),  # the answer
        (Kind.WHO_AM_I, "empire"),  # a clue
        (Kind.SPOT_MISTAKE, "themselves"),  # the passage
        (Kind.ORDER_EVENTS, "capital"),  # an item of order
        (Kind.MATCH_PAIRS, "Nero"),  # of match
        (Kind.SORT_GROUPS, "unnoticed"),  # of sort
    ],
)
def test_a_word_of_what_a_card_asks_is_found(db, kind, word):
    card = make_example_card(db, kind)

    result = search_cards(db, word)

    assert [found.card for found in result.cards] == [card]
    assert result.cards[0].content.kind == kind
    assert result.total == 1


@pytest.mark.parametrize(
    "word",
    [
        "gods",  # a wrong choice
        "quoted",  # the quote
        "explained",  # the explanation
        "Meditations",  # the title of the topic
        "Aurelius",  # its author
    ],
)
def test_a_word_that_a_result_does_not_show_is_not_found(db, word):
    add_card(
        db,
        kind=Kind.MULTIPLE_CHOICE,
        answer="Our judgements",
        choices=["Our judgements", "Other people", "Bad luck", "The gods"],
        source_quote="the quoted passage",
        explanation="It is explained here.",
    )

    result = search_cards(db, word)

    assert (result.cards, result.total) == ([], 0)


@pytest.mark.parametrize(
    "search",
    [
        "sargon",
        "SARGON",
        "Šárgón",
        "king assyr",
        "assyr king",
        "  king,  Assyrian?! ",
        "which assyrian king",
    ],
)
def test_case_accents_punctuation_and_order_do_not_matter(db, search):
    add_card(db, question="Which Assyrian king built a palace?", answer="Šargon, the second.")

    assert found_questions(db, search) == ["Which Assyrian king built a palace?"]


def test_all_words_are_needed(db):
    add_card(db, question="Which Assyrian king built a palace?")

    assert found_questions(db, "king babylon") == []


def test_the_start_of_a_word_is_enough_but_the_middle_is_not(db):
    add_card(db, question="Who was making bread?", answer="The baker.")

    assert found_questions(db, "mak") == ["Who was making bread?"]
    assert found_questions(db, "king") == []


@pytest.mark.parametrize("search", ["the", "th", "the stoa"])
def test_the_word_the_is_found_like_any_other_also_at_the_start(db, search):
    add_card(db, question="The Stoa was founded by whom?", answer="Zeno.")

    assert found_questions(db, search) == ["The Stoa was founded by whom?"]


def test_cards_in_every_state_of_all_topics_are_found_in_the_order_of_the_page(db):
    older = make_topic(db, title="Assyria")
    older.created_at = datetime(2026, 12, 1, tzinfo=UTC)
    newer = make_topic(db, title="Babylon")
    newer.created_at = datetime(2026, 12, 2, tzinfo=UTC)
    older_source, newer_source = make_source(db, older), make_source(db, newer)
    make_card(db, older_source, question="Palace, active?")
    make_card(db, older_source, question="Palace, removed?").suspended = True
    make_card(db, older_source, question="Palace, left out?").set_aside = True
    make_card(db, newer_source, question="Palace, another topic?")
    make_ai_chosen_card(db, newer_source, question="Palace, AI-chosen?")
    db.flush()

    assert found_questions(db, "palace") == [
        "Palace, another topic?",
        "Palace, AI-chosen?",
        "Palace, active?",
        "Palace, removed?",
        "Palace, left out?",
    ]


@pytest.mark.parametrize("search", ["", "   ", "a", " é ", "?!", "a."])
def test_a_search_of_fewer_than_two_letters_or_digits_is_none(db, search):
    add_card(db)

    assert search_cards(db, search) is None


@pytest.mark.parametrize("search", ["wh", "w d", "42"])
def test_two_letters_or_digits_are_enough(db, search):
    add_card(db, question="Where does it say 42?", answer="Down there.")

    assert search_cards(db, search).total == 1


def test_only_the_first_cards_are_given_and_all_are_counted(db):
    source = make_source(db, make_topic(db))
    for number in range(1, MAX_FOUND_CARDS + 2):
        make_card(db, source, question=f"Palace {number}?")

    result = search_cards(db, "palace")

    assert MAX_FOUND_CARDS == 50
    assert [found.card.question for found in result.cards] == [f"Palace {n}?" for n in range(1, 51)]
    assert result.total == 51
