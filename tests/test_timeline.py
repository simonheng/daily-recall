"""The rules of the timeline, without database or model: which things the app keeps, how it lists them, and
which of them a question puts in order.
"""

import logging

import pytest

from quiz.models import TimelineEntry
from quiz.timeline.checks import UnusableThingError, Years, checked_entry, looked_up_years
from quiz.timeline.entries import copy_lookups, merged_entries, things_to_look_up, uses_common_era
from quiz.timeline.ordering import comes_before, groups_of, in_clear_order, is_clearly_over_before
from tests.raw_cards import SEARCHED_PAGE


def thing(
    quote: str,
    name: str,
    when: str = "",
    start: str = "",
    end: str = "",
    kind: str = "ruled",
    precision: str = "year",
    era: str = "AD",
    group: str = "",
) -> dict:
    """A thing as the model writes it."""
    return {
        "kind": kind,
        "group": group,
        "name": name,
        "when": when,
        "start": start,
        "end": end,
        "precision": precision,
        "era": era,
        "quote": quote,
    }


def checked(quote: str, name: str, **fields: str) -> TimelineEntry:
    """The entry of a thing whose notes are its quote."""
    return checked_entry(thing(quote, name, **fields), quote)


def years(entry: TimelineEntry) -> tuple[int | None, int | None]:
    return entry.start_year, entry.end_year


def refusal(raw_thing: object, notes: str) -> str:
    with pytest.raises(UnusableThingError) as problem:
        checked_entry(raw_thing, notes)
    return str(problem.value)


# --- Years -----------------------------------------------------------------------------------------


def test_about_and_bc():
    entry = checked(
        "Hammurabi reigned c 1808 - 1776 BCE.",
        "Hammurabi",
        when="c 1808 - 1776 BCE",
        start="1808",
        end="1776",
        precision="about",
        era="BC",
    )

    assert years(entry) == (-1808, -1776)
    assert entry.precision == "about"
    assert entry.when_text == "c 1808 - 1776 BCE"


def test_ad():
    entry = checked(
        "Henry VII ruled from 1485 to 1509.", "Henry VII", when="from 1485 to 1509", start="1485", end="1509"
    )

    assert years(entry) == (1485, 1509)


def test_from_bc_to_ad():
    entry = checked(
        "Augustus lived from 63 BC to 14 AD.",
        "Augustus",
        when="from 63 BC to 14 AD",
        start="63",
        end="14",
        kind="lived",
        era="BC to AD",
    )

    assert years(entry) == (-63, 14)


@pytest.mark.parametrize(
    "when, start, end, era, expected",
    [
        ("14th century BC", "14", "", "BC", (-1400, -1301)),
        ("18th century", "18", "", "AD", (1701, 1800)),
        ("14th to 13th century BC", "14", "13", "BC", (-1400, -1201)),
        ("12th and 13th centuries", "12", "13", "AD", (1101, 1300)),
    ],
    ids=["BC", "AD", "two BC", "two AD"],
)
def test_centuries(when, start, end, era, expected):
    entry = checked(
        f"The kingdom lasted in the {when}.",
        "kingdom",
        when=when,
        start=start,
        end=end,
        kind="period",
        precision="century",
        era=era,
    )

    assert years(entry) == expected
    assert entry.precision == "century"


def test_an_event_without_an_end_ends_in_its_year():
    entry = checked(
        "The Armada was defeated in 1588.",
        "The Armada is defeated",
        when="in 1588",
        start="1588",
        kind="event",
    )

    assert years(entry) == (1588, 1588)


def test_a_person_without_an_end_has_none():
    entry = checked("Henry VII became king in 1485.", "Henry VII", when="in 1485", start="1485")

    assert years(entry) == (1485, None)


@pytest.mark.parametrize(
    "words, saved",
    [
        ("In 879", "879"),
        ("in 879", "879"),
        ("IN 879", "879"),
        ("in about 879", "about 879"),
        ("879 BCE", "879 BCE"),
        ("Around 879", "Around 879"),
        ("From 879 to 899", "From 879 to 899"),
        ("Inca year 879", "Inca year 879"),
        ("in or around 879", "in or around 879"),
    ],
)
def test_a_time_is_saved_without_a_leading_in(words, saved):
    entry = checked(f"Alfred became king. {words}.", "Alfred", when=words, start="879")

    assert entry.when_text == saved
    assert years(entry)[0] in (879, -879)


def test_a_person_without_a_year_stays():
    entry = checked("Lady Jane Grey was queen for nine days.", "Lady Jane Grey", when="for nine days")

    assert years(entry) == (None, None)
    assert entry.when_text == ""


@pytest.mark.parametrize(
    "when, start, end, precision, expected",
    [
        ("1914-18", "1914", "1918", "year", (1914, 1918)),
        ("1914–18", "1914", "1918", "year", (1914, 1918)),
        ("1509/10", "1509", "1510", "year", (1509, 1510)),
        ("609-05 BC", "609", "605", "year", (-609, -605)),
        ("10,000 BC", "10000", "", "about", (-10000, None)),
        ("the fifth century BC", "5", "", "century", (-500, -401)),
        ("Nineteenth century", "19", "", "century", (1801, 1900)),
        ("the twenty-first century", "21", "", "century", (2001, 2100)),
        ("the fifth and sixth centuries", "5", "6", "century", (401, 600)),
        ("the 1840s", "1840", "", "about", (1840, None)),
        ("4th July 1776", "1776", "", "year", (1776, None)),
    ],
)
def test_the_numbers_that_the_words_of_a_time_mean(when, start, end, precision, expected):
    entry = checked(
        f"Someone reigned {when}.", "Someone", when=when, start=start, end=end, precision=precision, era=""
        if "BC" in when else "AD",
    )  # fmt: skip

    assert years(entry) == expected


@pytest.mark.parametrize(
    "when, start, end, model_era, expected",
    [
        ("331 BC", "331", "", "AD", (-331, None)),
        ("331 B.C.", "331", "", "AD", (-331, None)),
        ("612BCE", "612", "", "AD", (-612, None)),
        ("721 to 705 BC", "721", "705", "BC to AD", (-721, -705)),
        ("AD 1485", "1485", "", "BC", (1485, None)),
        ("1588 CE", "1588", "", "BC", (1588, None)),
        ("63 BC - AD 14", "63", "14", "BC", (-63, 14)),
        ("63 BC to 14 AD", "63", "14", "AD", (-63, 14)),
        # Without such a word the model says it, as the notes can be in another language.
        ("331 v.Chr.", "331", "", "BC", (-331, None)),
        ("331", "331", "", "AD", (331, None)),
        # Only the whole word counts.
        ("ADAM 1485", "1485", "", "BC", (-1485, None)),
    ],
)
def test_the_words_of_the_notes_say_the_era(when, start, end, model_era, expected):
    entry = checked(f"Someone: {when}.", "Someone", when=when, start=start, end=end, era=model_era)

    assert years(entry) == expected


def test_a_decade_of_an_event_is_about_its_first_year():
    entry = checked(
        "Unrest spread in the 1840s.",
        "Unrest spreads",
        when="in the 1840s",
        start="1840",
        kind="event",
        precision="about",
    )

    assert years(entry) == (1840, 1840)


@pytest.mark.parametrize(
    "when, start, precision, reason",
    [
        ("the 14th century", "14", "year", "not marked as a century"),
        ("the fifth century", "5", "about", "not marked as a century"),
        ("the 3rd year of his reign", "3", "year", "not marked as a century"),
        ("the 3rd millennium BC", "3", "century", "a millennium"),
        ("two millennia, from 1000", "1000", "year", "a millennium"),
    ],
)
def test_what_is_no_year_is_dropped(when, start, precision, reason):
    notes = f"Someone reigned in {when}."
    raw = thing(notes, "Someone", when=when, start=start, precision=precision)

    assert reason in refusal(raw, notes)


@pytest.mark.parametrize(
    "when, start, end, expected",
    [
        ("from 27 BC to 14", "27", "14", (-27, 14)),
        ("from 27 BC to 476", "27", "476", (-27, 476)),
        ("from 27 B.C. to 14", "27", "14", (-27, 14)),
        ("from the 1st century BC to the second", "1", "2", (-100, 200)),
        ("721 to 705 BC", "721", "705", (-721, -705)),
        ("from 721 BC to 705 BC", "721", "705", (-721, -705)),
    ],
    ids=["to 14", "to 476", "with dots", "centuries", "BC at the end", "BC twice"],
)
def test_a_number_after_bc_can_be_after_christ(when, start, end, expected):
    precision = "century" if "century" in when else "year"

    entry = checked(
        f"Augustus ruled {when}.",
        "Augustus",
        when=when,
        start=start,
        end=end,
        precision=precision,
        era="BC to AD",
    )

    assert years(entry) == expected


@pytest.mark.parametrize(
    "when, start",
    [
        ("Around 4,000 years ago", "4000"),
        ("some 200 years later", "200"),
        ("200 Years Earlier", "200"),
        ("Only 1 year later", "1"),
        ("some 200 years after that", "200"),
        ("4 thousand years ago", "4"),
        # Where it is counted from is no year of the thing either.
        ("200 years after 1066", "200"),
        ("200 years after 1066", "1066"),
        ("200 years before 1066", "200"),
        ("200 years before 1066", "1066"),
        ("200 years after the conquest of 1066", "1066"),
        ("200 years after the fall of Nineveh in 612 BC", "612"),
        ("200 years afterwards", "200"),
    ],
)
def test_a_stretch_of_time_is_no_year(when, start):
    raw = thing(f"{when}, Sargon ruled.", "Sargon", when=when, start=start, era="BC")

    assert refusal(raw, f"{when}, Sargon ruled.") == "a stretch of time, not a year"


@pytest.mark.parametrize(
    "when, start, era, year",
    [
        ("2300 years before Christ", "2300", "BC", -2300),
        ("2000 years after Christ", "2000", "AD", 2000),
        ("In 1536, three years later", "1536", "AD", 1536),
        ("In 1536, 3 years later", "1536", "AD", 1536),
        ("In 1547, 38 years after his coronation", "1547", "AD", 1547),
        ("In 1100, 34 years after 1066", "1100", "AD", 1100),
        ("200 years before our era", "200", "BC", -200),
        ("38 years after his coronation, in 1547", "1547", "AD", 1547),
        ("44 years before Christ", "44", "BC", -44),
        ("2300 years before the birth of Christ", "2300", "BC", -2300),
        ("2300 years before the Christian era", "2300", "BC", -2300),
    ],
)
def test_a_year_next_to_the_word_years_stays(when, start, era, year):
    entry = checked(f"{when}, Sargon ruled.", "Sargon", when=when, start=start, era=era)

    assert entry.start_year == year


@pytest.mark.parametrize(
    "when, start, end, era, reason",
    [
        ("the 1800s", "1800", "", "AD", "a century above 21"),
        ("the 21st to the 22nd century", "21", "22", "AD", "a century above 21"),
        ("the 1st century", "1", "", "BC to AD", "a century from BC to AD without its end"),
    ],
)
def test_a_century_that_cannot_be_is_dropped(when, start, end, era, reason):
    quote = f"Ur grew in {when}."
    raw = thing(quote, "Ur", when=when, start=start, end=end, kind="period", precision="century", era=era)

    assert refusal(raw, quote) == reason


# --- What is kept ----------------------------------------------------------------------------------


def test_what_is_saved_of_a_person():
    entry = checked(
        "Henry VII ruled from 1485 to 1509.",
        "  Henry\nVII ",
        when="from 1485 to 1509",
        start="1485",
        end="1509",
        group="Kings of England",
    )

    assert (entry.kind, entry.name, entry.group_name) == ("ruled", "Henry VII", "Kings of England")
    assert entry.quote == "Henry VII ruled from 1485 to 1509."


@pytest.mark.parametrize("kind", ["event", "period"])
def test_only_people_have_a_group(kind):
    entry = checked("The war of 1642.", "war", when="1642", start="1642", kind=kind, group="Wars of England")

    assert entry.group_name == ""


def test_a_quote_with_a_slip_gets_the_words_of_the_notes():
    notes = "The court moved. Henry VII ruled England from the year 1485 until his death in 1509."
    raw = thing(
        "Henry VII ruled England from the year 1485 untill his death in 1509.",
        "Henry VII",
        when="1485",
        start="1485",
    )

    assert checked_entry(raw, notes).quote == (
        "Henry VII ruled England from the year 1485 until his death in 1509."
    )


def test_case_and_punctuation_of_the_quote_do_not_matter():
    entry = checked_entry(
        thing("HENRY VII ruled 1485 1509", "henry vii", when="1485-1509", start="1485", end="1509"),
        "Henry VII ruled: 1485–1509.",
    )

    assert years(entry) == (1485, 1509)


# --- What is dropped -------------------------------------------------------------------------------

NOTES = (
    "Sargon II ruled from 721 to 705 BC. The Battle of 1066 changed England. The Stoa lasted from 1808 on. "
    "A great flood came. Nobody knows more about Sennacherib than that he died in 681."
)
SARGON = "Sargon II ruled from 721 to 705 BC."


def sargon(**changes: str) -> dict:
    fields = {"when": "from 721 to 705 BC", "start": "721", "end": "705", "era": "BC"}
    return thing(SARGON, "Sargon II", **fields | changes)


def test_the_good_one_is_kept():
    assert years(checked_entry(sargon(), NOTES)) == (-721, -705)


@pytest.mark.parametrize(
    "raw_thing, reason",
    [
        ("Sargon II", "not an object"),
        (sargon(kind="battle"), "unknown kind"),
        (sargon(precision="decade"), "unknown precision"),
        (sargon() | {"name": "  "}, "no name"),
        (sargon() | {"quote": "Sargon II conquered the whole world."}, "not in the notes"),
        (sargon(when="from 722 to 705 BC", start="722"), "quote does not have its time"),
        (sargon(when=""), "quote does not have its time"),
        (sargon() | {"name": "Shalmaneser"}, "quote does not name it"),
        (sargon(kind="period") | {"name": "Assyria"}, "quote does not name it"),
        (sargon(start="720"), "not in its time"),
        (sargon(end="70"), "not in its time"),
        (sargon(start="c 721"), "not a year"),
        (sargon(start="0"), "not a year"),
        # Without "BC" in the time, the model's word counts.
        (sargon(when="from 721 to 705", era="AD"), "ends before it starts"),
        (sargon(when="from 721 to 705", era="CE"), "unknown era"),
        # A model does not always keep to the form of the answer.
        (sargon(when="from 721 to 705") | {"era": ["BC"]}, "unknown era"),
        (sargon() | {"start": None}, "not a year"),
        (thing("The Battle of 1066 changed England.", "Battle of 1066", when="1066", start="1066",
               kind="event"), "name has its year"),
        (thing("A great flood came.", "The great flood", kind="event"), "without a year"),
        (thing("he died in 681", "he", when="in 681", end="681"), "only the year it ended"),
    ],
)  # fmt: skip
def test_why_a_thing_is_dropped(raw_thing, reason):
    assert reason in refusal(raw_thing, NOTES)


def test_years_written_as_numbers_are_read_too():
    entry = checked_entry(sargon() | {"start": 721, "end": 705}, NOTES)

    assert years(entry) == (-721, -705)


def test_a_part_of_a_number_is_not_the_year():
    raw = thing("The Stoa lasted from 1808 on.", "Stoa", when="from 1808", start="18", kind="period")

    assert "not in its time" in refusal(raw, NOTES)


def test_an_event_needs_no_name_in_its_quote():
    raw = thing(SARGON, "Sargon takes the throne", when="from 721", start="721", kind="event", era="BC")

    assert years(checked_entry(raw, NOTES)) == (-721, -721)


# --- Merging ---------------------------------------------------------------------------------------


def entry(
    name: str,
    start: int | None = None,
    end: int | None = None,
    kind: str = "ruled",
    precision: str = "year",
    group: str = "",
    when: str | None = None,
) -> TimelineEntry:
    return TimelineEntry(
        name=name,
        kind=kind,
        group_name=group,
        start_year=start,
        end_year=end,
        precision=precision,
        when_text=f"{start} to {end}" if when is None else when,
    )


def listed(*entries: TimelineEntry) -> list[tuple[str, int | None, int | None]]:
    return [(one.name, one.start_year, one.end_year) for one in merged_entries(list(entries))]


def test_the_same_twice_counts_once():
    assert listed(entry("The Stoa", -300, -200), entry("stoa", -300, -200)) == [("The Stoa", -300, -200)]


@pytest.mark.parametrize("dated_first", [True, False])
def test_dated_wins_over_undated(dated_first):
    both = [entry("Sargon II", -721, -705), entry("Sargon II")]

    assert listed(*both if dated_first else both[::-1]) == [("Sargon II", -721, -705)]


def test_undated_twice_counts_once():
    assert listed(entry("Atahualpa"), entry("Atahualpa")) == [("Atahualpa", None, None)]


def test_an_end_that_one_of_them_lacks_is_no_difference():
    assert listed(entry("Sargon II", -721), entry("Sargon II", -721, -705)) == [("Sargon II", -721, -705)]


@pytest.mark.parametrize(
    "other",
    [entry("Sargon II", -722, -705), entry("Sargon II", -721, -700)],
    ids=["another start", "another end"],
)
def test_with_different_years_both_go_out(caplog, other):
    caplog.set_level(logging.INFO, logger="quiz.timeline")

    assert listed(entry("Sargon II", -721, -705), other, entry("Sargon II")) == []
    assert "Sargon II" in caplog.text


@pytest.mark.parametrize("longer_first", [True, False])
def test_an_event_of_one_year_and_the_same_over_several_is_kept_with_the_longer_time(longer_first):
    both = [entry("The war", 1914, 1918, "event"), entry("The war", 1914, 1914, "event")]

    assert listed(*both if longer_first else both[::-1]) == [("The war", 1914, 1918)]


@pytest.mark.parametrize("kind", ["ruled", "period"])
def test_an_end_in_the_year_of_the_start_is_one_of_what_is_no_event(kind):
    assert listed(entry("Sargon II", -721, -721, kind), entry("Sargon II", -721, -705, kind)) == []


@pytest.mark.parametrize("kind", ["ruled", "lived", "worked"])
@pytest.mark.parametrize("other_kind", ["ruled", "lived", "worked"])
def test_a_person_with_years_is_not_also_listed_without_them(kind, other_kind):
    assert listed(entry("Pericles", kind=kind), entry("pericles", -495, -429, other_kind)) == [
        ("pericles", -495, -429)
    ]


def test_nor_when_those_years_differ_among_themselves():
    assert (
        listed(
            entry("Pericles", kind="lived"),
            entry("Pericles", -461, -429, "ruled"),
            entry("Pericles", -450, -429, "ruled"),
        )
        == []
    )


@pytest.mark.parametrize("other_kind", ["event", "period"])
def test_a_person_without_a_year_is_listed_next_to_another_sort_of_thing(other_kind):
    merged = listed(entry("Victoria"), entry("Victoria", 1837, 1901, other_kind))

    assert merged == [("Victoria", 1837, 1901), ("Victoria", None, None)]


@pytest.mark.parametrize("century_first", [True, False])
@pytest.mark.parametrize("precision", ["year", "about"])
def test_exact_years_stay_next_to_a_century(century_first, precision):
    both = [
        entry("Pericles", -500, -401, "lived", "century"),
        entry("Pericles", -495, -429, "lived", precision),
    ]

    assert listed(*both if century_first else both[::-1]) == [("Pericles", -495, -429)]


def test_two_different_centuries_go_out():
    assert (
        listed(
            entry("Pericles", -500, -401, "lived", "century"),
            entry("Pericles", -400, -301, "lived", "century"),
        )
        == []
    )


def test_the_same_name_of_another_kind_is_another_thing():
    assert listed(entry("Assyria", -900, -600, "period"), entry("Assyria", -700, -700, "event")) == [
        ("Assyria", -900, -600),
        ("Assyria", -700, -700),
    ]


def test_they_are_in_order_of_time_and_those_without_a_year_come_last():
    merged = listed(
        entry("Unknown"), entry("AD", 14, 37), entry("Long", -721, -600), entry("Short", -721, -705)
    )

    assert [name for name, _, _ in merged] == ["Short", "Long", "AD", "Unknown"]


# --- Which comes before which ----------------------------------------------------------------------


def span(start: int, end: int | None = None, precision: str = "year") -> TimelineEntry:
    return entry(f"{start} to {end}", start, end, precision=precision)


@pytest.mark.parametrize(
    "first, second",
    [
        (span(1485, 1509), span(1509, 1547)),
        (span(-900, -600), span(-700, -500)),
        (span(-495, -429), span(-470, -399)),
        (span(1, None), span(3, 5)),
        (span(1, 10), span(3, None)),
        (span(-1400, -1301, "century"), span(-1300, -1201, "century")),
        (span(1701, 1750), span(1801, 1900, "century")),
        # "About" is ignored: the dates of one book fit each other.
        (span(10, 20, "about"), span(11, 21, "about")),
    ],
    ids=[
        "a shared year",
        "overlapping",
        "lives that overlap",
        "no end first",
        "no end second",
        "two centuries",
        "before a century",
        "about",
    ],
)
def test_one_comes_before_the_other(first, second):
    assert comes_before(first, second)
    assert not comes_before(second, first)


@pytest.mark.parametrize(
    "one, other",
    [
        (span(1, 5), span(1, 9)),
        (span(1, 10), span(3, 5)),
        (span(1, 10), span(3, 10)),
        (span(1588, 1588), span(1588, 1588)),
        (span(1, None), span(1, 5)),
        (span(-1400, -1301, "century"), span(-1350, -1250)),
        (span(1750, 1801), span(1801, 1900, "century")),
        (span(1, None), span(101, 200, "century")),
    ],
    ids=[
        "the same start",
        "one inside the other",
        "the same end",
        "two events in one year",
        "the same start and no end",
        "overlapping a century",
        "a shared year with a century",
        "no end before a century",
    ],
)
def test_neither_comes_before_the_other(one, other):
    assert not comes_before(one, other)
    assert not comes_before(other, one)


def searched_span(start: int, end: int | None = None, precision: str = "year") -> TimelineEntry:
    """A time with years that are not from the notes."""
    one = span(start, end, precision)
    one.web_url = SEARCHED_PAGE
    return one


@pytest.mark.parametrize(
    "first, second, is_clear",
    [
        (span(1, 100), span(110, 120), True),
        (span(1, 101), span(110, 120), False),
        (span(1, 100, "about"), span(160, 170), True),
        (span(1, 100, "about"), span(159, 170), False),
        (span(1, 100), span(160, 170, "about"), True),
        (span(1, 100), span(159, 170, "about"), False),
        (span(1, 100, "about"), span(210, 220, "about"), True),
        (span(1, 100, "about"), span(209, 220, "about"), False),
        (span(-800, -701, "century"), span(-691, -650), True),
        (span(-800, -701, "century"), span(-692, -650), False),
        (span(-800, -750), span(-700, -601, "century"), True),
        # What starts before 1000 BC is taken as wide as "about".
        (span(-1800, -1750), span(-1640, -1600), True),
        (span(-1800, -1750), span(-1641, -1600), False),
        (span(-1050, -1020), span(-960, -940), True),
        (span(-1050, -1020), span(-961, -940), False),
        (span(1, None), span(500, 600), False),
        (span(1, 100), span(500, None), True),
    ],
)
def test_clearly_over_is_10_years_before_with_what_is_uncertain_taken_wide(first, second, is_clear):
    assert is_clearly_over_before(first, second) == is_clear


def test_both_can_be_taken_as_about():
    # The second starts after 1000 BC, so by itself it is not taken wide.
    first, second = span(-1050, -1020), span(-960, -940)

    assert not is_clearly_over_before(first, second, both_are_about=True)
    assert is_clearly_over_before(first, span(-910, -900), both_are_about=True)


def assert_order_between_notes_and_internet(first: tuple, second: tuple, is_clear: bool) -> None:
    """For each of the two as the one from the internet. `first` and `second` are a start, an end and maybe a
    precision.
    """
    for pair in [(span(*first), searched_span(*second)), (searched_span(*first), span(*second))]:
        assert comes_before(*pair) == is_clear, pair
        assert not comes_before(pair[1], pair[0])


@pytest.mark.parametrize(
    "first, second, is_clear",
    [
        ((1485, 1509), (1509, 1547), True),
        # Overlapping is fine, as long as it starts and ends at least 3 years earlier.
        ((1500, 1520), (1503, 1523), True),
        ((1500, 1520), (1501, 1530), False),
        ((1500, 1520), (1502, 1530), False),
        ((1500, 1520), (1510, 1521), False),
        ((1500, 1520), (1510, 1522), False),
        ((1500, 1520), (1501, 1521), False),
        ((1500, None), (1600, 1650), False),
        ((1500, 1520), (1600, None), False),
        ((1401, 1500, "century"), (1501, 1520), True),
        ((1401, 1500, "century"), (1450, 1520), False),
        ((-999, -980), (-975, -960), True),
        ((-1000, -990), (-985, -960), True),
    ],
)
def test_between_notes_and_internet_starts_and_ends_are_3_years_apart(first, second, is_clear):
    assert_order_between_notes_and_internet(first, second, is_clear)


@pytest.mark.parametrize(
    "first, second, is_clear",
    [
        # Two datings of the same age: the son would come before the father.
        ((-1749, -1712), (-1728, -1686), False),
        ((-1800, -1750), (-1640, -1600), True),
        ((-1800, -1750), (-1641, -1600), False),
        # One of the two starting before 1000 BC is enough, and then both are taken wide.
        ((-1002, -990), (-975, -960), False),
        ((-1100, -1050), (-940, -900), True),
        ((-1100, -1050), (-941, -900), False),
    ],
)
def test_between_notes_and_internet_before_1000_bc_the_first_must_be_clearly_over(first, second, is_clear):
    assert_order_between_notes_and_internet(first, second, is_clear)


@pytest.mark.parametrize("make", [span, searched_span])
def test_two_of_the_same_origin_need_no_gap(make):
    assert comes_before(make(1, 100), make(100, 120))
    assert comes_before(make(1500, 1520), make(1501, 1521))


def test_a_king_of_the_internet_between_two_of_the_notes_is_asked_with_them():
    things = [
        entry("Henry VIII", 1509, 1547),
        entry("Mary I", 1553, 1558),
        searched_entry("Edward VI", 1547, 1553),
    ]

    assert [names_of(group) for group in groups_of(things)] == [["Henry VIII", "Edward VI", "Mary I"]]


def test_a_searched_year_of_another_dating_of_early_times_is_not_asked():
    things = [entry("Hammurabi", -1728, -1686), searched_entry("Samsu-iluna", -1749, -1712)]

    assert names_of(in_clear_order(things)) == ["Hammurabi"]


def names_of(entries: list[TimelineEntry]) -> list[str]:
    return [one.name for one in entries]


def test_what_is_in_clear_order_stays_and_is_put_in_order_of_time():
    things = [entry("C", 50, 60), entry("A", 10, 20), entry("B", 30, 40)]

    assert names_of(in_clear_order(things)) == ["A", "B", "C"]


def test_the_one_with_the_most_clashes_leaves_first(caplog):
    caplog.set_level(logging.INFO, logger="quiz.timeline")
    things = [entry("Empire", 1, 100), entry("A", 10, 20), entry("B", 30, 40), entry("C", 50, 60)]

    assert names_of(in_clear_order(things)) == ["A", "B", "C"]
    assert "Empire" in caplog.text


@pytest.mark.parametrize("first_read", ["Armada", "Fire"])
def test_of_two_with_as_many_clashes_the_one_read_last_leaves(first_read):
    both = [entry("Armada", 1588, 1588), entry("Fire", 1588, 1588)]
    in_read_order = sorted(both, key=lambda one: one.name != first_read)

    assert names_of(in_clear_order(in_read_order)) == [first_read]


def test_two_with_the_same_words_for_their_time_can_not_be_told_apart():
    things = [entry("A", 10, 20, when="Then"), entry("B", 30, 40, when="then."), entry("C", 50, 60)]

    assert names_of(in_clear_order(things)) == ["A", "C"]


def searched_entry(name: str, start: int, end: int) -> TimelineEntry:
    one = entry(name, start, end)
    one.web_url = SEARCHED_PAGE
    return one


def test_a_searched_year_never_pushes_out_one_of_the_notes():
    # Of the notes alone it would be the one with the most clashes.
    spanning = entry("Spanning", 10, 1000)
    searched_ones = [searched_entry(f"S{number}", 100 * number, 100 * number + 50) for number in (1, 2, 3)]

    assert names_of(in_clear_order([spanning, *searched_ones])) == ["Spanning"]


def test_of_one_of_each_the_one_of_the_notes_stays_also_when_it_was_read_last():
    things = [searched_entry("Searched", 19, 39), entry("Noted", 20, 40)]

    assert names_of(in_clear_order(things)) == ["Noted"]


def test_searched_years_that_fit_those_of_the_notes_are_put_in_order_among_them():
    things = [
        searched_entry("Late", 500, 550),
        entry("A", 10, 30),
        searched_entry("Spanning", 100, 400),
        searched_entry("S1", 110, 130),
        searched_entry("S2", 200, 230),
        searched_entry("Near A", 12, 60),
        entry("B", 700, 730),
    ]

    assert names_of(in_clear_order(things)) == ["A", "S1", "S2", "Late", "B"]


# --- The things of each question -------------------------------------------------------------------


def kings(count: int, kind: str = "ruled", group: str = "Kings") -> list[TimelineEntry]:
    """Kings who follow each other from the year 100, named 0, 1, 2 and so on: no name is in a time."""
    return [
        entry(str(number), 100 + 10 * number, 110 + 10 * number, kind, group=group) for number in range(count)
    ]


@pytest.mark.parametrize(
    "count, expected",
    [
        (2, []),
        (3, ["012"]),
        (5, ["01234"]),
        (6, ["0123", "2345"]),
        (8, ["0123", "2345", "4567"]),
        (9, ["0123", "2345", "5678"]),
    ],
)
def test_long_lists_are_cut_into_groups_that_overlap(count, expected):
    groups = groups_of(kings(count))

    assert ["".join(names_of(group)) for group in groups] == expected


def test_thirteen_give_four_groups_with_everyone_in_one():
    groups = groups_of(kings(13))

    assert [[int(name) for name in names_of(group)] for group in groups] == [
        [0, 1, 2, 3],
        [3, 4, 5, 6],
        [6, 7, 8, 9],
        [9, 10, 11, 12],
    ]


def test_kinds_and_groups_of_people_never_mix():
    things = [
        *kings(3),
        *kings(3, "lived"),
        *kings(3, group="Popes"),
        *kings(3, group=""),
        *kings(3, "event", group=""),
        *kings(3, "period", group=""),
    ]

    groups = groups_of(things)

    assert sorted((group[0].kind, group[0].group_name, len(group)) for group in groups) == [
        ("event", "", 3),
        ("lived", "Kings", 3),
        ("period", "", 3),
        ("ruled", "", 3),
        ("ruled", "Kings", 3),
        ("ruled", "Popes", 3),
    ]
    assert all(len({(one.kind, one.group_name) for one in group}) == 1 for group in groups)


def test_a_group_written_in_another_case_is_the_same_group():
    things = kings(3)
    things[2].group_name = "kings."

    assert len(groups_of(things)) == 1


def test_what_has_no_year_is_in_no_question():
    things = [*kings(2), entry("Unknown", group="Kings")]

    assert groups_of(things) == []


def test_what_left_in_a_clash_comes_back_when_nothing_that_stayed_clashes_with_it():
    things = [
        entry("A", 10, 30),
        entry("B", 1, 100),
        entry("E", 120, 140),
        entry("D", 50, 150),
        entry("C", 60, 90),
    ]

    assert names_of(in_clear_order(things)) == ["A", "C", "E"]


@pytest.mark.parametrize("naming_first", [True, False])
def test_two_clash_when_the_time_of_one_names_the_other(naming_first):
    pair = [entry("Edward", 30, 40, when="from 30, when Henry died"), entry("Henry", 10, 20)]
    things = [*(pair if naming_first else pair[::-1]), entry("Mary", 50, 60)]

    # Of the two, the one read last leaves.
    assert names_of(in_clear_order(things)) == [("Edward" if naming_first else "Henry"), "Mary"]


def test_a_thing_whose_time_names_it_is_in_no_question():
    named = entry("Henry", 40, 50, group="Kings", when="in 40, and Henry died in 50")

    groups = groups_of([*kings(3), named])

    assert ["".join(names_of(group)) for group in groups] == ["012"]
    assert "Henry" in names_of(merged_entries([named]))


@pytest.mark.parametrize("when", ["In the 1840s", "the mid-1840's", "the 40s BC"])
def test_a_decade_is_in_no_question_but_stays_on_the_list(when):
    decade = entry("Unrest", 40, 50, group="Kings", when=when)

    groups = groups_of([*kings(3), decade])

    assert ["".join(names_of(group)) for group in groups] == ["012"]
    assert "Unrest" in names_of(merged_entries([decade]))


# --- Years from the internet -----------------------------------------------------------------------


def found(start: str, end: str, era: str = "BC", precision: str = "year") -> dict:
    """The years of one thing as the model writes them after a search."""
    page_quote = f"from {start} to {end}"
    return {"start": start, "end": end, "era": era, "precision": precision, "page_quote": page_quote}


@pytest.mark.parametrize(
    "raw, kind, expected",
    [
        (found("1114", "1076"), "ruled", Years("1114 - 1076 BC", -1114, -1076, "year")),
        (found("63", "14", "BC to AD"), "lived", Years("63 BC - 14 AD", -63, 14, "year")),
        (found("1952", "", "AD"), "lived", Years("from 1952", 1952, None, "year")),
        (found("612", "612", precision="about") | {"start": 612, "end": 612}, "ruled",
         Years("c 612 BC", -612, -612, "about")),
    ],
)  # fmt: skip
def test_years_from_the_internet_get_words_of_the_app(raw, kind, expected):
    assert looked_up_years(raw, kind) == expected


@pytest.mark.parametrize(
    "raw, problem",
    [
        (found("", ""), "no year"),
        (found("", "1076"), "no year"),
        (found("circa 1114", "1076"), "not a year"),
        (found("0", "14", "AD"), "not a year"),
        (found("-1114", "1076"), "not a year"),
        (found("1114", "1076", "BCE"), "unknown era"),
        (found("1114", "1076", ""), "unknown era"),
        (found("1114", "1076", precision="decade"), "unknown precision"),
        # Only the notes can say a century.
        (found("14", "", precision="century"), "unknown precision"),
        (found("1076", "1114"), "it ends before it starts"),
        ({}, "not a year"),
    ],
)
def test_years_from_the_internet_that_are_not_used(raw, problem):
    with pytest.raises(UnusableThingError, match=problem):
        looked_up_years(raw, "ruled")


def kept(
    name: str,
    start: int | None = None,
    end: int | None = None,
    kind: str = "ruled",
    web_url: str = "",
    looked_up: bool = False,
) -> TimelineEntry:
    """An entry of the list, with a year of the notes unless it has a `web_url`."""
    return TimelineEntry(
        kind=kind,
        group_name="Kings" if kind in ("ruled", "lived", "worked") else "",
        name=name,
        when_text="" if start is None else f"{start} - {end}",
        start_year=start,
        end_year=end,
        precision="year",
        quote=f"{name} was there.",
        web_url=web_url,
        web_title="Kings" if web_url else "",
        looked_up=looked_up or bool(web_url),
    )


def test_a_year_of_the_notes_counts_before_one_of_the_internet():
    from_the_internet = kept("Ashur", -900, -880, web_url=SEARCHED_PAGE)
    from_the_notes = kept("Ashur", -911, -891)

    assert merged_entries([from_the_internet, from_the_notes]) == [from_the_notes]


def test_the_year_of_the_internet_counts_before_no_year():
    undated = kept("Ashur")
    from_the_internet = kept("Ashur", -900, -880, web_url=SEARCHED_PAGE)

    assert merged_entries([undated, from_the_internet]) == [from_the_internet]


def test_what_is_looked_up_are_people_and_periods_without_a_year_in_the_order_read():
    entries = [
        kept("Zimri"),
        kept("The Old Kingdom", kind="period"),
        kept("Ashur", -911, -891),
        kept("Bela"),
    ]

    assert [entry.name for entry in things_to_look_up(entries)] == ["Zimri", "The Old Kingdom", "Bela"]


def test_what_is_not_looked_up():
    entries = [
        # Looked up before without a result, which holds for the same name in later notes too.
        kept("Zimri", looked_up=True),
        kept("zimri."),
        # A year of the notes for this kind, or for a person under another kind.
        kept("Ashur"),
        kept("Ashur", -911, -891),
        kept("Bela"),
        kept("Bela", -700, -650, kind="lived"),
        # Looked up with a result.
        kept("Elah", -886, -885, web_url=SEARCHED_PAGE),
        kept("Elah"),
    ]

    assert things_to_look_up(entries) == []


def looked_up_row(name: str, start: int | None = None, web_url: str = "") -> TimelineEntry:
    """What a search says about one thing that it was asked for, as it comes back: not saved."""
    return TimelineEntry(
        kind="ruled",
        name=name,
        when_text=None if start is None else "885 BC",
        start_year=start,
        end_year=start,
        precision=None if start is None else "year",
        web_url=web_url,
        web_title="Kings" if web_url else "",
        looked_up=True,
    )


def test_looked_up_years_go_to_every_entry_of_a_thing_and_no_result_is_remembered():
    zimri, zimri_again, bela, elah = kept("Zimri"), kept("Zimri"), kept("Bela"), kept("Elah")
    dated_meanwhile = kept("Bela", -700, -650)
    entries = [zimri, zimri_again, bela, elah, dated_meanwhile]

    copy_lookups(entries, [looked_up_row("zimri.", -885, SEARCHED_PAGE), looked_up_row("Bela")])

    for entry in (zimri, zimri_again):
        assert (entry.when_text, entry.start_year, entry.end_year) == ("885 BC", -885, -885)
        assert (entry.precision, entry.web_url, entry.web_title) == ("year", SEARCHED_PAGE, "Kings")
        assert entry.looked_up
        # The words of the notes stay.
        assert entry.quote == "Zimri was there."
    assert (bela.start_year, bela.web_url, bela.looked_up) == (None, "", True)
    # Not asked about.
    assert not elah.looked_up
    # What the notes say is never changed.
    assert (dated_meanwhile.start_year, dated_meanwhile.web_url) == (-700, "")


def test_only_what_was_looked_up_is_copied():
    # Such as the entries of the topic, of which new notes get what was looked up before.
    known = [kept("Zimri", -900, -890), kept("Bela")]
    zimri, bela = kept("Zimri"), kept("Bela")

    copy_lookups([zimri, bela], known)

    assert (zimri.start_year, zimri.looked_up, bela.looked_up) == (None, False, False)


def test_a_topic_writes_bce_when_a_time_of_its_notes_does():
    notes = [kept("Sargon", -721, -705), kept("Zimri")]
    assert not uses_common_era(notes)

    notes[0].when_text = "721 - 705 BCE"
    assert uses_common_era(notes)

    # The words that the app wrote itself say nothing about the notes.
    notes[0].web_url = SEARCHED_PAGE
    assert not uses_common_era(notes)
