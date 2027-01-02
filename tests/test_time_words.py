"""What the words of a time mean. How a thing of the timeline uses it is in test_timeline.py."""

import pytest

from quiz.timeline.time_words import (
    first_and_last_year,
    in_common_era_words,
    names_a_decade,
    number_follows_era,
    numbers_meant,
    ordinals_in,
    says_common_era,
    words_for_years,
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


@pytest.mark.parametrize(
    "start, end, era, precision, words",
    [
        (1114, 1076, "BC", "year", "1114 - 1076 BC"),
        (1808, 1776, "BC", "about", "c 1808 - 1776 BC"),
        (1509, 1547, "AD", "year", "1509 - 1547"),
        (63, 14, "BC to AD", "year", "63 BC - 14 AD"),
        (612, 612, "BC", "year", "612 BC"),
        (1066, 1066, "AD", "about", "c 1066"),
        (1, 1, "BC to AD", "year", "1 BC - 1 AD"),
        (1952, None, "AD", "year", "from 1952"),
        (1808, None, "BC", "about", "from c 1808 BC"),
        # Years before 1000 could be read as something else without "AD".
        (98, 117, "AD", "year", "98 - 117 AD"),
        (999, 1002, "AD", "year", "999 - 1002 AD"),
        (1000, 1002, "AD", "year", "1000 - 1002"),
        (476, None, "AD", "about", "from c 476 AD"),
    ],
)
def test_the_words_for_years_from_the_internet(start, end, era, precision, words):
    assert words_for_years(start, end, era, precision) == words


@pytest.mark.parametrize(
    "words, expected",
    [
        ("1792 - 1750 BC", "1792 - 1750 BCE"),
        ("27 BC - 14 AD", "27 BCE - 14 CE"),
        ("from c 98 AD", "from c 98 CE"),
        ("1509 - 1547", "1509 - 1547"),
    ],
)
def test_the_words_of_a_topic_that_writes_bce_and_ce(words, expected):
    assert in_common_era_words(words) == expected


@pytest.mark.parametrize(
    "words, expected",
    [
        ("883 - 859 BCE", True),
        ("43 CE", True),
        ("from 5 B.C.E.", True),
        ("883 - 859 BC", False),
        ("AD 43", False),
        ("the peace of 1648", False),
    ],
)
def test_whether_a_time_says_bce_or_ce(words, expected):
    assert says_common_era(words) == expected


@pytest.mark.parametrize(
    "words, expected",
    [("from 27 BC to 14", True), ("from the 1st century BC to the second", True), ("721 to 705 BC", False),
     ("721 BC to 705 BC", False), ("from 27 to 14", False)],
)  # fmt: skip
def test_whether_a_number_follows_the_last_bc(words, expected):
    assert number_follows_era(words) == expected
