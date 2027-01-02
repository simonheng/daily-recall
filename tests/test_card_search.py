import pytest

from quiz.cards.search import search_cards
from quiz.cards.states import all_cards_of_topic
from quiz.question_types.kinds import Kind
from tests.factories import make_ai_chosen_card, make_card, make_example_card, make_source, make_topic


def found_questions(db, topic_id: int, search: str) -> list[str]:
    return [card.question for card in search_cards(all_cards_of_topic(db, topic_id), search)]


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

    assert search_cards([card], word) == [card]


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
    card = add_card(
        db,
        kind=Kind.MULTIPLE_CHOICE,
        answer="Our judgements",
        choices=["Our judgements", "Other people", "Bad luck", "The gods"],
        source_quote="the quoted passage",
        explanation="It is explained here.",
    )

    assert search_cards([card], word) == []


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
    card = add_card(db, question="Which Assyrian king built a palace?", answer="Šargon, the second.")

    assert found_questions(db, card.topic_id, search) == ["Which Assyrian king built a palace?"]


def test_all_words_are_needed(db):
    card = add_card(db, question="Which Assyrian king built a palace?")

    assert found_questions(db, card.topic_id, "king babylon") == []


def test_the_start_of_a_word_is_enough_but_the_middle_is_not(db):
    card = add_card(db, question="Who was making bread?", answer="The baker.")

    assert found_questions(db, card.topic_id, "mak") == ["Who was making bread?"]
    assert found_questions(db, card.topic_id, "king") == []


@pytest.mark.parametrize("search", ["the", "th", "the stoa"])
def test_the_word_the_is_found_like_any_other_also_at_the_start(db, search):
    card = add_card(db, question="The Stoa was founded by whom?", answer="Zeno.")

    assert found_questions(db, card.topic_id, search) == ["The Stoa was founded by whom?"]


def test_the_cards_of_the_topic_are_found_in_every_state_in_the_order_made(db):
    topic = make_topic(db, title="Assyria")
    source = make_source(db, topic)
    make_card(db, source, question="Palace, active?")
    make_card(db, source, question="Palace, removed?", suspended=True)
    make_card(db, source, question="Palace, left out?").set_aside = True
    make_ai_chosen_card(db, make_source(db, topic, ai_chosen=True), question="Palace, AI-chosen?")
    make_card(db, make_source(db, make_topic(db, title="Babylon")), question="Palace, another topic?")
    db.flush()

    assert found_questions(db, topic.id, "palace") == [
        "Palace, active?",
        "Palace, removed?",
        "Palace, left out?",
        "Palace, AI-chosen?",
    ]


@pytest.mark.parametrize("search", ["", "   ", "a", " é ", "?!", "a."])
def test_a_search_of_fewer_than_two_letters_or_digits_is_none(db, search):
    card = add_card(db)

    assert search_cards([card], search) is None


@pytest.mark.parametrize("search", ["wh", "w d", "42"])
def test_two_letters_or_digits_are_enough(db, search):
    card = add_card(db, question="Where does it say 42?", answer="Down there.")

    assert search_cards([card], search) == [card]


def test_all_cards_that_match_are_given(db):
    source = make_source(db, make_topic(db))
    for number in range(1, 52):
        make_card(db, source, question=f"Palace {number}?")

    found = found_questions(db, source.topic_id, "palace")

    assert found == [f"Palace {number}?" for number in range(1, 52)]
