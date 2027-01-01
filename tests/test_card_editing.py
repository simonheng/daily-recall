import pytest

from quiz.cards.editing import with_edited_texts
from quiz.question_types.compare_topics import CompareTopics
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import TYPES_BY_KIND
from quiz.question_types.spot_mistake import SpotMistake
from tests.card_contents import match_pairs, order_events, sort_groups, spot_mistake, who_am_i
from tests.factories import CONTENT_EXAMPLES

# Words that occur once in the passage of the spot example, so that they also do as its right phrase.
NEW_TEXTS = ["Things", "themselves", "do", "not", "touch", "the", "soul", "in", "any", "way"]


@pytest.mark.parametrize(
    "content",
    [
        order_events(),
        match_pairs(),
        sort_groups(),
        spot_mistake(),
        who_am_i(),
        CompareTopics(other_quote="Justice is harmony."),
    ],
)
def test_saving_the_form_without_changes_changes_nothing(content):
    assert with_edited_texts(content, content.editable_texts()) == content


@pytest.mark.parametrize("kind", list(Kind))
def test_every_type_keeps_all_the_new_texts(kind):
    content = TYPES_BY_KIND[kind].model_validate(CONTENT_EXAMPLES.get(kind, {}))
    labels = list(content.editable_texts())
    new_texts = dict(zip(labels, NEW_TEXTS[: len(labels)], strict=True))

    assert content.with_texts(new_texts).editable_texts() == new_texts


def test_edited_event_keeps_its_place_and_quote():
    content = order_events("a", "b", "c")
    assert content.editable_texts() == {"Event 1": "a", "Event 2": "b", "Event 3": "c"}

    edited = with_edited_texts(content, {"Event 2": " better b "})

    assert [event.text for event in edited.events] == ["a", "better b", "c"]
    assert edited.quotes() == content.quotes()
    assert content.events[1].text == "b"


def test_edit_both_sides_of_a_pair():
    edited = with_edited_texts(match_pairs(), {"Item 2": "Sargon the Second", "Match 2": "Khorsabad"})

    assert (edited.pairs[1].left, edited.pairs[1].right) == ("Sargon the Second", "Khorsabad")
    assert edited.pairs[0] == match_pairs().pairs[0]


def test_statements_move_along_with_a_renamed_group():
    edited = with_edited_texts(sort_groups(), {"Group 1": " The north ", "Statement 4": "New statement"})

    assert edited.groups == ["The north", "Babylonia"]
    assert [statement.group for statement in edited.statements] == [
        "The north",
        "Babylonia",
        "The north",
        "Babylonia",
    ]
    assert edited.statements[3].text == "New statement"


def test_group_names_can_be_swapped():
    edited = with_edited_texts(sort_groups(), {"Group 1": "Babylonia", "Group 2": "Assyria"})

    assert edited.groups == ["Babylonia", "Assyria"]
    assert [statement.group for statement in edited.statements][:2] == ["Babylonia", "Assyria"]


def test_only_spot_the_mistake_shows_a_text_that_can_not_be_edited():
    content = spot_mistake()

    assert content.fixed_texts() == {"Passage": content.passage}
    assert order_events().fixed_texts() == {}


@pytest.mark.parametrize(
    ("content", "answer", "problem"),
    [
        (
            who_am_i("I am a city.", "I lie on the Tigris.", "I fell in 612 BC."),
            "612 BC",
            "A clue gives the answer away. Clues can't contain the answer.",
        ),
        (who_am_i(), "Ashurbanipal", ""),
        # What the model may not do, I may do in the edit form.
        (sort_groups(["Statement", "About"], ["Statement", "About"] * 2), "", ""),
        (match_pairs(("a", "a too"), ("b", "2"), ("c", "3")), "", ""),
    ],
)
def test_what_a_type_refuses_after_an_edit(content, answer, problem):
    assert content.problem_after_edit(answer) == problem


def test_edit_the_phrases_of_a_mistake():
    content = spot_mistake()
    assert list(content.editable_texts()) == ["Right phrase", "Wrong phrase"]

    edited = with_edited_texts(content, {"Right phrase": "Nineveh", "Wrong phrase": "Babylon"})

    assert edited == SpotMistake(passage=content.passage, original_phrase="Nineveh", wrong_phrase="Babylon")


def test_a_passage_sent_anyway_is_not_taken_over():
    content = spot_mistake()

    assert with_edited_texts(content, {"Passage": "Nineveh fell in 612 BC, they say."}) == content


def test_edited_clue_keeps_its_quote():
    content = who_am_i("a", "b", "c")
    assert content.editable_texts() == {"Clue 1": "a", "Clue 2": "b", "Clue 3": "c"}

    edited = with_edited_texts(content, {"Clue 3": "d"})

    assert [clue.text for clue in edited.clues] == ["a", "b", "d"]
    assert edited.quotes() == content.quotes()


@pytest.mark.parametrize(
    ("content", "texts", "message"),
    [
        (order_events("a", "b", "c"), {"Event 2": "  "}, "Event 2 can't be empty."),
        (order_events("a", "b", "c"), {"Event 2": "A"}, "The events must all be different."),
        (sort_groups(), {"Group 1": "Babylonia"}, "The groups must all be different."),
        (
            spot_mistake(),
            {"Right phrase": "700 BC"},
            "The right phrase must occur exactly once in the passage.",
        ),
    ],
)
def test_edit_problems_are_fit_to_show_the_user(content, texts, message):
    with pytest.raises(ValueError) as error:
        with_edited_texts(content, texts)

    assert str(error.value) == message
