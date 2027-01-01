"""Tests for quiz/question_types/: the list of types, what each one stores and what follows from it."""

import pytest
from pydantic import ValidationError

from quiz.cards.checks import validate_generated_card
from quiz.cards.editing import card_edit_from, update_card
from quiz.models import Card
from quiz.question_types.base import QuestionType, first_problem
from quiz.question_types.compare_topics import CompareTopics
from quiz.question_types.kinds import Kind
from quiz.question_types.order_events import OrderEvents
from quiz.question_types.placement import PlacementQuestion
from quiz.question_types.registry import (
    KIND_LABELS,
    QUESTION_TYPES,
    SPECIAL_KINDS,
    load_content,
    require_complete,
)
from quiz.question_types.sort_groups import SortGroups
from quiz.question_types.who_am_i import Clue, WhoAmI
from quiz.web.helpers import TEMPLATES_DIR
from tests.card_contents import (
    match_pairs,
    order_events,
    sort_groups,
    spot_mistake,
    timeline_order,
    who_am_i,
)
from tests.factories import make_example_card
from tests.raw_cards import GOOD_CHOICES, SECTION, free_text, multiple_choice

KINDS_WITHOUT_CONTENT = [Kind.MULTIPLE_CHOICE, Kind.FREE_TEXT, Kind.DEFEND_VIEW]
RAW_CARDS_WITHOUT_CONTENT = {
    Kind.MULTIPLE_CHOICE: multiple_choice(GOOD_CHOICES),
    Kind.FREE_TEXT: free_text(),
    Kind.DEFEND_VIEW: free_text() | {"kind": "defend_view"},
}

# --- The list of types ----------------------------------------------------------------------------


def test_the_registry_has_every_kind_once_in_the_order_of_the_settings_page():
    assert [question_type.kind for question_type in QUESTION_TYPES] == list(Kind)


def test_the_special_types_take_turns_in_this_order():
    assert SPECIAL_KINDS == [
        Kind.ORDER_EVENTS,
        Kind.MATCH_PAIRS,
        Kind.SORT_GROUPS,
        Kind.SPOT_MISTAKE,
        Kind.WHO_AM_I,
        Kind.DEFEND_VIEW,
    ]


def test_a_type_without_a_label_is_refused():
    class Timeline(QuestionType):
        kind = Kind.FREE_TEXT

    with pytest.raises(TypeError, match="The question type Timeline has no label."):
        require_complete(Timeline)


def test_the_message_names_each_missing_part():
    class Timeline(QuestionType):
        pass

    with pytest.raises(TypeError, match="The question type Timeline has no kind, label."):
        require_complete(Timeline)


def test_an_incomplete_placement_type_is_refused_with_every_missing_part():
    class Timeline(PlacementQuestion):
        label = "Timeline"

    missing = (
        "kind, choice_texts, editable_texts, place_texts, quotes, right_placements, with_quotes, with_texts"
    )
    with pytest.raises(TypeError, match=f"The question type Timeline has no {missing}."):
        require_complete(Timeline)


@pytest.mark.parametrize("folder", ["questions", "answers"])
@pytest.mark.parametrize("kind", list(Kind))
def test_every_type_has_its_templates(kind, folder):
    assert (TEMPLATES_DIR / folder / f"{kind}.html").is_file()


# --- Checks of each kind --------------------------------------------------------------------------


@pytest.mark.parametrize("texts", [("a", "b"), ("a", "b", "c", "d", "e", "f")])
def test_order_needs_three_to_five_events(texts):
    with pytest.raises(ValidationError):
        order_events(*texts)


def test_order_events_must_differ_in_more_than_case_and_punctuation():
    with pytest.raises(ValidationError, match="events must all be different"):
        order_events("Nineveh falls", "The Nineveh falls.", "Ashur is founded")


@pytest.mark.parametrize("pair_count", [2, 6])
def test_match_needs_three_to_five_pairs(pair_count):
    with pytest.raises(ValidationError):
        match_pairs(*[(f"left {number}", f"right {number}") for number in range(pair_count)])


def test_match_uses_no_text_twice_on_a_side():
    with pytest.raises(ValidationError, match="items must all be different"):
        match_pairs(("a", "1"), ("A", "2"), ("c", "3"))
    with pytest.raises(ValidationError, match="matches must all be different"):
        match_pairs(("a", "1"), ("b", "1"), ("c", "3"))


def test_match_allows_the_same_text_on_both_sides():
    assert match_pairs(("Ashur", "city"), ("Ishtar", "Ashur"), ("Nabu", "scribe"))


@pytest.mark.parametrize("groups", [["Only one"], ["a", "b", "c", "d"], ["Assyria", "assyria"]])
def test_sort_needs_two_or_three_different_groups(groups):
    with pytest.raises(ValidationError):
        sort_groups(groups=groups, statement_groups=(groups * 4)[:4])


@pytest.mark.parametrize("statement_count", [3, 7])
def test_sort_needs_four_to_six_statements(statement_count):
    with pytest.raises(ValidationError):
        sort_groups(statement_groups=(["Assyria", "Babylonia"] * 4)[:statement_count])


@pytest.mark.parametrize(
    "statement_groups",
    [
        ["Assyria", "Assyria", "Assyria", "Assyria"],  # Babylonia is not used
        ["Assyria", "Babylonia", "Egypt", "Assyria"],  # Egypt is not a group
    ],
)
def test_sort_statements_and_groups_must_fit_together(statement_groups):
    with pytest.raises(ValidationError, match="every group needs a statement"):
        sort_groups(statement_groups=statement_groups)


def test_sort_statements_must_differ():
    statements = [{"text": "Same", "group": group, "quote": "q"} for group in ["a", "b", "a", "b"]]
    with pytest.raises(ValidationError, match="statements must all be different"):
        SortGroups(groups=["a", "b"], statements=statements)


@pytest.mark.parametrize("original_phrase", ["539 BC", "61", "Medes and Persians"])
def test_spot_original_phrase_must_be_in_the_passage_as_whole_words(original_phrase):
    with pytest.raises(ValidationError, match="exactly once"):
        spot_mistake(original_phrase=original_phrase, wrong_phrase="something else")


def test_spot_original_phrase_must_occur_only_once():
    with pytest.raises(ValidationError, match="exactly once"):
        spot_mistake(passage="Ur was a city. Ur was rich.", original_phrase="Ur", wrong_phrase="Uruk")


def test_spot_phrase_inside_a_longer_word_does_not_count_as_an_occurrence():
    assert spot_mistake(passage="The art of the party.", original_phrase="art", wrong_phrase="end")


def test_spot_wrong_phrase_must_differ_in_more_than_case_and_punctuation():
    with pytest.raises(ValidationError, match="must differ"):
        spot_mistake(original_phrase="612 BC", wrong_phrase="612 bc.")


def test_spot_passage_has_at_most_sixty_words():
    sixty_words = "612 " + "word " * 59
    assert spot_mistake(passage=sixty_words, original_phrase="612", wrong_phrase="539")
    with pytest.raises(ValidationError, match="at most 60 words"):
        spot_mistake(passage=sixty_words + "more", original_phrase="612", wrong_phrase="539")


@pytest.mark.parametrize("clue_count", [2, 5])
def test_who_am_i_needs_three_or_four_clues(clue_count):
    with pytest.raises(ValidationError):
        who_am_i(*[f"clue {number}" for number in range(clue_count)])


def test_clues_must_differ_but_may_share_a_quote():
    with pytest.raises(ValidationError, match="The clues must all be different."):
        who_am_i("I was a king.", "I was a king!", "I had a library.")

    same_quote = "Ashurbanipal was a king with a library in Nineveh."
    texts = ["I lived in Nineveh.", "I was a king.", "I had a library."]
    assert WhoAmI(clues=[Clue(text=text, quote=same_quote) for text in texts])


def test_empty_texts_are_rejected():
    with pytest.raises(ValidationError, match="can't be empty"):
        CompareTopics(other_quote="  ")


def test_texts_are_put_on_one_line():
    content = spot_mistake(passage=" Nineveh fell\nin 612  BC. ", original_phrase="612\nBC")

    assert content.passage == "Nineveh fell in 612 BC."
    assert content.original_phrase == "612 BC"


# --- Using the content ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "content"),
    [
        (Kind.ORDER_EVENTS, order_events()),
        (Kind.MATCH_PAIRS, match_pairs()),
        (Kind.TIMELINE_ORDER, timeline_order()),
        (Kind.SORT_GROUPS, sort_groups()),
        (Kind.SPOT_MISTAKE, spot_mistake()),
        (Kind.WHO_AM_I, who_am_i()),
        (Kind.COMPARE_TOPICS, CompareTopics(other_quote="Justice is harmony.")),
    ],
)
def test_content_survives_being_stored_on_a_card(kind, content):
    assert load_content(Card(kind=kind, content=content.model_dump())) == content


@pytest.mark.parametrize("stored_content", [None, {"left": "over"}])
@pytest.mark.parametrize("kind", KINDS_WITHOUT_CONTENT)
def test_a_type_without_content_loads_as_an_object_without_fields(kind, stored_content):
    content = load_content(Card(kind=kind, content=stored_content))

    assert content.kind == kind
    assert content.model_dump() == {}


@pytest.mark.parametrize("kind", KINDS_WITHOUT_CONTENT)
def test_a_new_card_of_a_type_without_content_saves_none(kind):
    raw_card = RAW_CARDS_WITHOUT_CONTENT[kind] | {"content": {"made up": "by the model"}}

    assert validate_generated_card(raw_card, SECTION).card.content is None


@pytest.mark.parametrize("kind", KINDS_WITHOUT_CONTENT)
def test_an_edited_card_of_a_type_without_content_saves_none(db, kind):
    card = make_example_card(db, kind)

    update_card(db, card, card_edit_from(card))
    db.expire(card)

    assert card.content is None


def test_quotes_gives_one_quote_per_item():
    assert order_events("a", "b", "c").quotes() == ["quote about a", "quote about b", "quote about c"]
    assert match_pairs(("a", "1"), ("b", "2"), ("c", "3")).quotes() == ["a: q", "b: q", "c: q"]
    assert sort_groups().quotes() == ["quote 1", "quote 2", "quote 3", "quote 4"]
    assert who_am_i("a", "b", "c").quotes() == ["quote for a", "quote for b", "quote for c"]


def test_the_passage_is_the_quote_of_spot_the_mistake():
    assert spot_mistake().quotes() == ["Nineveh fell in 612 BC to the Medes and Babylonians."]


def test_a_comparison_has_no_quote_of_its_own_notes_in_its_content():
    assert CompareTopics(other_quote="From the other topic.").quotes() == []


def test_solution_texts_are_readable():
    assert order_events("a", "b", "c").solution() == "1. a\n2. b\n3. c"
    assert match_pairs(("a", "1"), ("b", "2"), ("c", "3")).solution() == "a → 1\nb → 2\nc → 3"
    assert sort_groups().solution() == (
        "Assyria: Statement about 1; Statement about 3\nBabylonia: Statement about 2; Statement about 4"
    )
    assert spot_mistake().solution() == "“539 BC” should be “612 BC”"


@pytest.mark.parametrize(
    "kind",
    [Kind.MULTIPLE_CHOICE, Kind.FREE_TEXT, Kind.WHO_AM_I, Kind.COMPARE_TOPICS, Kind.DEFEND_VIEW],
)
def test_the_solution_of_a_type_with_an_answer_of_its_own_is_none(db, kind):
    assert load_content(make_example_card(db, kind)).solution() is None


def test_reveals_answer_finds_the_answer_in_any_clue():
    clues = who_am_i("I am old.", "I am a poem.", "They call me the EPIC of Gilgamesh.")

    assert clues.reveals_answer("The Epic of Gilgamesh")
    assert who_am_i("a", "b", "Ashurbanipal's library").reveals_answer("Ashurbanipal")
    assert not clues.reveals_answer("Ashurbanipal")


def test_the_quote_of_a_clue_may_contain_the_answer():
    clues = [
        Clue(text=text, quote="Ashurbanipal had a library.") for text in ["I read.", "I ruled.", "I wrote."]
    ]

    assert not WhoAmI(clues=clues).reveals_answer("Ashurbanipal")


def test_reveals_answer_only_looks_at_whole_words():
    assert not who_am_i("I grew during trade.", "I am a city.", "I lie in Sumer.").reveals_answer("Ur")


@pytest.mark.parametrize(
    ("statement", "problem"),
    [
        ("The STOICS see virtue as the only good", "a statement contains the name of a group"),
        ("Unlike the Epicureans, they served the state", "a statement contains the name of a group"),
        ("Stoicism was taught in a hall", ""),
        ("Virtue is the only good", ""),
    ],
)
def test_statement_names_a_group(statement, problem):
    content = sort_groups(["The Stoics", "Epicureans"], ["The Stoics", "Epicureans"] * 2)
    content.statements[2].text = statement

    assert content.problem_in_new_card("", "", "") == problem


@pytest.mark.parametrize(
    ("right", "problem"),
    [
        ("The city of SARGON-II!", "a match contains the name of an item"),
        ("The city of Sargon", ""),
        ("Successor of Sennacherib", "a match contains the name of an item"),  # another item, not its own
    ],
)
def test_match_names_an_item(right, problem):
    content = match_pairs(("Sennacherib", "Nineveh"), ("Sargon II", right), ("Ashurnasirpal II", "Nimrud"))

    assert content.problem_in_new_card("", "", "") == problem


ORDER_NOTES = "Ashur was founded first. In 612 BC Nineveh fell. Two years later Harran fell too."


@pytest.mark.parametrize(
    ("whens", "problem"),
    [
        (["first", "In 612 BC", "Two years later"], ""),
        (["FIRST", "in 612 BC.", "two years later"], ""),
        # Cards that were saved before, or written by hand, don't say when.
        ([None, None, None], ""),
        (["first", "in 614 BC", None], "the notes don't say when an event happened"),
        (["first", "", None], "the notes don't say when an event happened"),
        (["first", "In 612 BC", "in 612 BC"], "two events happened at the same date"),
        # Without a number, the same words can point to different moments.
        (["Two years later", "Two years later", None], ""),
    ],
)
def test_when_the_events_happened(whens, problem):
    events = [
        {"text": f"Event {number}", "quote": "q"} | ({} if when is None else {"when": when})
        for number, when in enumerate(whens)
    ]

    assert OrderEvents(events=events).problem_in_new_card("", ORDER_NOTES, "") == problem


@pytest.mark.parametrize(
    ("notes", "whens", "problem"),
    [
        # The model writes a date its own way, so only its numbers must be in the notes.
        ("He was born in 356 and died in 323 BC.", ["in 356 BC", "in 323 BC"], ""),
        ("Athens was freed in 510 B.C.", ["510 BC"], ""),
        ("He lived in the 4th century.", ["4th century BC"], ""),
        ("He was born in 356.", ["in 35"], "the notes don't say when an event happened"),
        ("He was born in 356.", ["from 356 to 323"], "the notes don't say when an event happened"),
        # A number may stick to letters in one of the two.
        ("He won in 490BC.", ["in 490 BC"], ""),
        ("He won in 490 BC.", ["490BC"], ""),
        ("It was May 4th, 1940.", ["4 May 1940"], ""),
        # The same date with other small words before it.
        ("In 490 BC they won.", ["In 490 BC", "490 BC"], "two events happened at the same date"),
        ("In 490 BC they won.", ["in the year 490 BC", "on 490 BC"], "two events happened at the same date"),
        ("In 490 BC they won.", ["at 490 BC", "The year 490 BC"], "two events happened at the same date"),
        # One date inside another can still be another date.
        ("It fell in 510 BC.", ["510 BC", "two years after 510 BC"], ""),
        ("In May 1940 and June 1940.", ["May 1940", "June 1940"], ""),
    ],
)
def test_the_date_of_an_event(notes, whens, problem):
    whens = whens + [None] * (3 - len(whens))
    events = [{"when": when, "text": f"Event {number}", "quote": "q"} for number, when in enumerate(whens)]

    assert OrderEvents(events=events).problem_in_new_card("", notes, "") == problem


def test_when_an_event_happened_is_not_stored():
    events = [{"when": "first", "text": text, "quote": "q"} for text in ["a", "b", "c"]]

    assert OrderEvents(events=events).model_dump() == {
        "events": [{"text": text, "quote": "q"} for text in ["a", "b", "c"]]
    }


def test_first_problem_leaves_out_technical_details():
    with pytest.raises(ValidationError) as error:
        spot_mistake(wrong_phrase="612 BC")

    assert first_problem(error.value) == "The wrong phrase must differ from the right phrase."


@pytest.mark.parametrize("count", [2, 6])
def test_a_timeline_question_needs_three_to_five_things(count):
    with pytest.raises(ValidationError):
        timeline_order(*[(f"name {number}", f"when {number}") for number in range(count)])


def test_a_timeline_question_uses_no_name_and_no_time_twice():
    with pytest.raises(ValidationError, match="The names must all be different."):
        timeline_order(("Henry", "1485"), ("henry", "1509"), ("Edward", "1547"))
    with pytest.raises(ValidationError, match="The times must all be different."):
        timeline_order(("Henry", "in 1485"), ("Mary", "In 1485."), ("Edward", "1547"))


def test_the_places_of_a_timeline_question_are_the_times():
    content = timeline_order()

    assert content.place_texts() == ["1485", "1509", "1547"]
    assert content.choice_texts() == ["Henry VII", "Henry VIII", "Edward VI"]
    assert content.solution() == "1485 → Henry VII\n1509 → Henry VIII\n1547 → Edward VI"
    assert content.quotes() == ["Henry VII: q", "Henry VIII: q", "Edward VI: q"]
    assert list(content.editable_texts()) == ["Name 1", "When 1", "Name 2", "When 2", "Name 3", "When 3"]


def test_a_timeline_question_is_called_place_in_time():
    assert KIND_LABELS[Kind.TIMELINE_ORDER] == "Place in time"


def test_only_timeline_questions_come_from_the_timeline():
    assert [each.kind for each in QUESTION_TYPES if each.from_timeline] == [
        Kind.TIMELINE_ORDER,
        Kind.SAME_TIME,
    ]


# --- Asking the question --------------------------------------------------------------------------


def test_only_who_am_i_hides_the_title_of_the_topic():
    assert [each.kind for each in QUESTION_TYPES if each.hides_topic_title] == [Kind.WHO_AM_I]


@pytest.mark.parametrize("kind", [Kind.MULTIPLE_CHOICE, Kind.FREE_TEXT, Kind.COMPARE_TOPICS])
def test_a_type_answered_in_one_step_shows_nothing_besides_the_card(db, kind):
    card = make_example_card(db, kind)

    assert load_content(card).first_step(card) == {}


@pytest.mark.parametrize(
    ("kind", "shown"),
    [
        (Kind.ORDER_EVENTS, "puzzle"),
        (Kind.MATCH_PAIRS, "puzzle"),
        (Kind.TIMELINE_ORDER, "puzzle"),
        (Kind.SORT_GROUPS, "puzzle"),
        (Kind.SPOT_MISTAKE, "words"),
        (Kind.WHO_AM_I, "clues"),
        (Kind.DEFEND_VIEW, "round"),
    ],
)
def test_a_type_answered_in_steps_has_a_first_one(db, kind, shown):
    card = make_example_card(db, kind)

    assert shown in load_content(card).first_step(card)


def test_a_comparison_is_graded_on_the_quotes_of_both_topics(db):
    card = make_example_card(db, Kind.COMPARE_TOPICS)

    quotes = load_content(card).quotes_for_grading(card)

    other_quote = load_content(card).other_quote
    assert quotes == f"Meditations: {card.source_quote}\nThe Republic: {other_quote}"


def test_free_text_is_graded_on_the_quote_of_its_card(db):
    card = make_example_card(db, Kind.FREE_TEXT)

    assert load_content(card).quotes_for_grading(card) == card.source_quote
