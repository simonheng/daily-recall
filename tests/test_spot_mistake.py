"""Tests for quiz/question_types/spot_mistake.py: the passage with the mistake, and what the page shows."""

from quiz.question_types.spot_mistake import SpotMistake, without_punctuation
from tests.card_contents import spot_mistake

# --- The words of the passage ---------------------------------------------------------------------


def words_and_wrong_words(passage: str, original_phrase: str, wrong_phrase: str):
    content = SpotMistake(passage=passage, original_phrase=original_phrase, wrong_phrase=wrong_phrase)
    words = content.passage_words()
    return " ".join(word.text for word in words), [word.text for word in words if word.is_wrong]


def test_passage_words_shows_the_wrong_phrase_and_marks_all_its_words():
    shown_passage, wrong_words = words_and_wrong_words(
        "Nineveh fell in 612 BC, after a siege.", "612 BC", "the year 539 BC"
    )

    assert shown_passage == "Nineveh fell in the year 539 BC, after a siege."
    assert wrong_words == ["the", "year", "539", "BC,"]


def test_punctuation_stays_attached_to_a_wrong_word():
    shown_passage, wrong_words = words_and_wrong_words(
        "It was “the first empire” (in history).", "first", "last"
    )

    assert shown_passage == "It was “the last empire” (in history)."
    assert wrong_words == ["last"]


def test_a_word_that_is_only_partly_replaced_is_wrong_as_a_whole():
    _, wrong_words = words_and_wrong_words("The neo-Assyrian empire.", "Assyrian", "Babylonian")

    assert wrong_words == ["neo-Babylonian"]


def test_the_same_words_elsewhere_in_the_passage_are_not_wrong():
    content = SpotMistake(
        passage="Babylon defeated Assyria.", original_phrase="Assyria", wrong_phrase="Babylon"
    )

    words = content.passage_words()

    assert [(word.text, word.is_wrong) for word in words] == [
        ("Babylon", False),
        ("defeated", False),
        ("Babylon.", True),
    ]


def test_mistake_at_the_start_of_the_passage():
    shown_passage, wrong_words = words_and_wrong_words("Ashur was a god.", "Ashur", "Marduk")

    assert shown_passage == "Marduk was a god."
    assert wrong_words == ["Marduk"]


def test_passage_parts_cuts_the_passage_around_the_right_phrase():
    assert spot_mistake().passage_parts() == (
        "Nineveh fell in ",
        "612 BC",
        " to the Medes and Babylonians.",
    )


# --- What the page shows --------------------------------------------------------------------------


def test_the_retry_names_the_word_tapped_first_without_its_punctuation():
    content = SpotMistake(passage="It was old, very old.", original_phrase="very", wrong_phrase="not")

    step = content.step(first_tap=2)

    assert step == {
        "words": ["It", "was", "old,", "not", "old."],
        "first_tap": 2,
        "first_tapped_word": "old",
    }


def test_a_lone_dash_stays_a_dash():
    assert without_punctuation("—") == "—"
    assert without_punctuation("(“old”),") == "old"
