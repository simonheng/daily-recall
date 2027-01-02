import pytest

from quiz.notes.texts import one_line, passage_quoted, quote_is_in_section, simplified_text

SECTION = """Things themselves do not touch the soul; our disturbance comes only
from our own judgements about them. Remove the judgement "I have been harmed" and the harm is gone."""

ASSYRIA = """Tiglath-Pileser III reformed the army in 745 BC. After him Sargon II took Samaria.
Then Sennacherib made Nineveh the capital. The Medes and Babylonians destroyed Nineveh in 612 BC.

- Ashurbanipal collected a great library of clay tablets
- He was cruel to his enemies"""

OTHER_SECTION = "Rome gave conquered peoples citizenship, and that made its empire last."


@pytest.mark.parametrize(
    ("text", "simplified"),
    [
        ("The Epic of Gilgamesh!", "epic of gilgamesh"),
        ("  Émile   Durkheim ", "emile durkheim"),
        ("Shamshi-Adad", "shamshi adad"),
        ("Theology", "theology"),
        ("?!", ""),
    ],
)
def test_simplified_text(text, simplified):
    assert simplified_text(text) == simplified


@pytest.mark.parametrize(
    ("text", "on_one_line"),
    [
        ("  The Medes\n\ndestroyed\tNineveh  in 612 BC.\r\n", "The Medes destroyed Nineveh in 612 BC."),
        (" \n\t ", ""),
    ],
)
def test_one_line(text, on_one_line):
    assert one_line(text) == on_one_line


def test_quote_match_ignores_case_and_whitespace():
    assert quote_is_in_section("THINGS themselves   do not\ntouch the soul", SECTION)


def test_quote_match_allows_small_differences():
    # Quotation marks dropped and one word changed.
    assert quote_is_in_section("Remove the judgement I have been harmed and the harm has gone", SECTION)


def test_quote_match_allows_small_differences_in_long_quotes():
    long_section = " ".join([SECTION, ASSYRIA, OTHER_SECTION])
    long_quote = long_section[:320].replace("harmed", "hurt")

    assert len(long_quote) > 200
    assert quote_is_in_section(long_quote, long_section)


def test_quote_match_rejects_unrelated_text():
    assert not quote_is_in_section("The best retreat is into your own mind", SECTION)
    assert not quote_is_in_section("   ", SECTION)
    assert not quote_is_in_section("...", SECTION)


def test_quote_match_rejects_the_same_words_in_another_order():
    assert not quote_is_in_section("the soul themselves do touch our judgements not Things", SECTION)


@pytest.mark.parametrize(
    "quote, is_accepted",
    [
        ("Things themselves do not touch the soul", True),
        ("things themselves DO not touch the soul.", True),
        ("Remove the judgement I have been harmed and the harm has gone", True),
        ("our disturbance comes only from our own judgments about them", True),
        ("our disturbance comes from our own judgements about them", True),
        ("our disturbance comes only from our own opinions about them", False),
        ("Remove the judgement and you are harmed", False),
        ("The best retreat is into your own mind", False),
        ("the harm is here", False),
        ("...", False),
        ("", False),
    ],
)
def test_which_quotes_are_accepted(quote, is_accepted):
    assert quote_is_in_section(quote, SECTION) is is_accepted


FIRST = (
    "Socrates argued in many of his conversations with the young people of Athens that all "
    "wrongdoing comes from ignorance."
)
SECOND = "Nobody, he held, ever does the wrong thing entirely on purpose."
THIRD = "So the cure for a bad life is not punishment but patient teaching."
ETHICS = f"{FIRST} {SECOND} {THIRD}"


def changed(sentence: str, old: str, new: str) -> str:
    """The sentence as a model might copy it, with one slip."""
    assert old in sentence
    return sentence.replace(old, new, 1)


@pytest.mark.parametrize(
    "quote, passage",
    [
        pytest.param(changed(FIRST, "ignorance", "everyone"), FIRST, id="shorter wrong word"),
        pytest.param(changed(FIRST, "ignorance", "carelessness"), FIRST, id="longer wrong word"),
        pytest.param(changed(FIRST, "Socrates", "Plato"), FIRST, id="wrong first word of the section"),
        pytest.param(changed(THIRD, "teaching.", "schooling."), THIRD, id="wrong last word of the section"),
        pytest.param(changed(SECOND, "wrong", "worst"), SECOND, id="sentence in the middle"),
        pytest.param(
            changed(f"{FIRST} {SECOND}", "young ", ""), f"{FIRST} {SECOND}", id="two sentences with a slip"
        ),
    ],
)
def test_a_quote_with_another_word_gives_the_whole_sentences_of_the_notes(quote, passage):
    assert passage_quoted(quote, ETHICS) == passage


def test_a_short_sentence_that_belongs_to_the_quote_comes_along():
    notes = f"{FIRST} Never force. {SECOND}"
    quote = changed(f"{FIRST} Never force.", "young ", "")

    assert passage_quoted(quote, notes) == f"{FIRST} Never force."


@pytest.mark.parametrize(
    "quote, sentence",
    [
        pytest.param(
            "Plato argued that only those who love wisdom should ever be trusted to rule a city.",
            "Plato (428–348 BC) argued that only those who love wisdom "
            "should ever be trusted to rule a city.",
            id="dropped near the start",
        ),
        pytest.param(
            "After a long siege the Medes and the Babylonians together took Nineveh in 612 BC.",
            "After a long siege the Medes and the Babylonians together took Nineveh in the summer of 612 BC.",
            id="dropped near the end",
        ),
        pytest.param(
            "Midas was a king of Phrygia, his name lives on in the story of the golden touch.",
            "Midas was a king of Phrygia—his name lives on in the tale of the golden touch.",
            id="long dash inside the sentence",
        ),
    ],
)
def test_no_part_of_a_sentence_is_lost(quote, sentence):
    notes = f"The notes start here. {sentence} And they go on."

    assert passage_quoted(quote, notes) == sentence


def test_a_list_item_without_a_full_stop_is_a_sentence_of_its_own():
    notes = """What we know about him:
- Ashurbanipal collected a great library of clay tablets
- He was very cruel to all of his enemies
1. He ruled from Nineveh"""
    quote = "Ashurbanipal collected a large library of clay tablets"

    assert passage_quoted(quote, notes) == "- Ashurbanipal collected a great library of clay tablets"


@pytest.mark.parametrize("separator", ["\n\n", "\n# ", "\n## ", "\n* ", "\n+ ", "\n• ", "\n2) "])
def test_a_sentence_ends_at_a_blank_line_and_before_a_list_item_or_heading(separator):
    sentence = "Ashurbanipal collected a great library of clay tablets"
    notes = f"The last great king{separator}{sentence}{separator}The fall of the empire"

    passage = passage_quoted(sentence.replace("great", "large"), notes)

    assert passage.removeprefix("* ").removeprefix("• ").endswith(sentence)
    assert "king" not in passage and "fall" not in passage


@pytest.mark.parametrize("ending", [".", "!", "?", '."', ".)", ".**", "?”"])
def test_closing_marks_stay_with_their_sentence(ending):
    sentence = f"Ashurbanipal collected a great library of clay tablets{ending}"
    notes = f"He was the last great king. {sentence} Then the empire fell."

    assert passage_quoted(sentence.replace("great", "large"), notes) == sentence


def test_a_wrapped_line_does_not_end_a_sentence():
    notes = "Socrates argued in many of his conversations that all\nwrongdoing comes from\nignorance."
    quote = "Socrates argued in many of his conversations that all wrongdoing comes from everyone."

    assert passage_quoted(quote, notes) == " ".join(notes.split())


@pytest.mark.parametrize(
    "quote",
    [
        "all WRONGDOING comes from ignorance",
        "that all, wrongdoing comes from ignorance!",
        "Nobody he held\never does the wrong thing",
        FIRST,
    ],
)
def test_a_quote_with_the_words_of_the_notes_stays_as_the_model_wrote_it(quote):
    assert passage_quoted(quote, ETHICS) == quote


def test_markdown_in_the_notes_does_not_change_a_quote():
    notes = "The cure is **patient teaching**, not punishment."

    assert passage_quoted("The cure is patient teaching, not punishment.", notes) == (
        "The cure is patient teaching, not punishment."
    )


def test_a_word_broken_at_the_end_of_a_line_does_not_change_a_quote():
    notes = "Athens is often called the first demo-\ncracy, but most of its people had no vote at all."
    quote = "Athens is often called the first democracy, but most of its people had no vote at all."

    assert passage_quoted(quote, notes) == quote


def test_letters_that_grow_in_lower_case_do_not_shift_the_sentences():
    notes = f"{'İ' * 60}. {FIRST} {SECOND}"

    assert passage_quoted(changed(FIRST, "ignorance", "everyone"), notes) == FIRST


@pytest.mark.parametrize("quote", ["The best retreat is into your own mind", "...", "", "   "])
def test_a_quote_that_is_not_in_the_notes_has_no_passage(quote):
    assert passage_quoted(quote, SECTION) is None


@pytest.mark.parametrize("marker", ["–", "—", "▪", "◦", "‣", "·", "●", "○"])
def test_every_kind_of_list_marker_starts_a_new_sentence(marker):
    items = [
        "Tiglath-Pileser III reformed the whole army of Assyria and its provinces",
        "Sargon II took the rich city of Samaria and led very many of its people away",
        "Sennacherib made the old city of Nineveh the new capital of his large empire",
    ]
    notes = "Kings of Assyria\n" + "\n".join(f"{marker} {item}" for item in items)
    quote = items[1].replace("its people", "his people")

    assert passage_quoted(quote, notes) == f"{marker} {items[1]}"


def test_a_compound_word_broken_at_its_hyphen_does_not_change_a_quote():
    notes = "Athens was the first well-\nknown demo-\ncracy, but most of its people had no vote at all."
    quote = "Athens was the first well-known democracy, but most of its people had no vote at all."

    assert passage_quoted(quote, notes) == quote
