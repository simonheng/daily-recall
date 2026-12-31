"""The rules of the timeline, without database or model: which things the app keeps, how it lists them, and
which of them a question puts in order.
"""

import logging

import pytest

from quiz.models import TimelineEntry
from quiz.timeline import (
    UnusableThingError,
    checked_entry,
    comes_before,
    groups_of,
    in_clear_order,
    merged_entries,
)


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
