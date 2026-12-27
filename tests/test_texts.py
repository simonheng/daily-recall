import pytest

from quiz.notes.texts import quote_is_in_section, simplified_text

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
