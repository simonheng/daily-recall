"""What the words of a time mean. How a thing of the timeline uses it is in test_timeline.py."""

import pytest

from quiz.time_words import (
    first_and_last_year,
    names_a_decade,
    numbers_meant,
    ordinals_in,
    written_era,
)


@pytest.mark.parametrize(
    "words, numbers",
    [
        ("from 1485 to 1509", {1485, 1509}),
        ("1914-18", {18, 1914, 1918}),
        ("1509/10", {10, 1509, 1510}),
        ("10,000 BC", {10000}),
        ("the fifth and 6th centuries", {5, 6}),
        ("long ago", set()),
    ],
)
def test_every_number_the_words_can_stand_for(words, numbers):
    assert numbers_meant(words) == numbers


@pytest.mark.parametrize(
    "words, ordinals",
    [("the 14th century", {14}), ("the Twenty-First century", {21}), ("in 1485", set())],
)
def test_the_places_in_a_row(words, ordinals):
    assert ordinals_in(words) == ordinals


@pytest.mark.parametrize(
    "words, era",
    [
        ("331 B.C.", "BC"),
        ("612BCE", "BC"),
        ("AD 1485", "AD"),
        ("63 BC to 14 CE", "BC to AD"),
        ("in 1485", None),
        ("ADAM 1485", None),
    ],
)
def test_the_era_that_is_written(words, era):
    assert written_era(words) == era


@pytest.mark.parametrize(
    "number, sign, precision, years",
    [
        (1485, 1, "year", (1485, 1485)),
        (1808, -1, "about", (-1808, -1808)),
        (18, 1, "century", (1701, 1800)),
        (14, -1, "century", (-1400, -1301)),
    ],
)
def test_the_years_a_number_covers(number, sign, precision, years):
    assert first_and_last_year(number, sign, precision) == years


@pytest.mark.parametrize("words", ["the 1840s", "the 1840's", "the 1840’s", "the mid-1840s", "the 40s BC"])
def test_a_decade(words):
    assert names_a_decade(words)


@pytest.mark.parametrize(
    "words", ["in 1840", "from 1840 to 1850", "the 1st of May 1840", "the 14th century", "for 20 seasons"]
)
def test_what_is_no_decade(words):
    assert not names_a_decade(words)
