"""What a question can put in order, without database or model: which things have a clear order, and which of
them each question asks.
"""

import logging
from collections import defaultdict
from itertools import combinations
from math import ceil

from quiz.models import TimelineEntry, YearPrecision
from quiz.notes.texts import contains_words, simplified_text
from quiz.timeline.entries import place_in_time
from quiz.timeline.time_words import names_a_decade

logger = logging.getLogger(__name__)

# A question puts 3 to 5 things in order. A longer list is cut into groups of 4 that overlap.
FEWEST_IN_A_QUESTION = 3
MOST_IN_A_QUESTION = 5
THINGS_IN_AN_OVERLAPPING_GROUP = 4

# Before 1000 BC, books can date the same thing decades apart. From then on they agree within a year or two.
DATINGS_DIFFER_BEFORE = -1000
# Sources count the first or the last year of a reign differently by one or two. So a year of the notes and
# one of the internet that are closer than this don't say which came first.
YEARS_COUNTED_DIFFERENTLY = 3
# For a time to be clearly over: the years until the next one starts, and how much wider an uncertain time is
# taken on both sides.
YEARS_BETWEEN = 10
YEARS_OF_ABOUT = 50


def comes_before(first: TimelineEntry, second: TimelineEntry) -> bool:
    """Does `first` clearly come before `second`? Both have a start year. One of the notes and one of the
    internet may be counted or dated differently, so between those two more is asked for.
    """
    if bool(first.web_url) == bool(second.web_url):
        return _starts_and_ends_earlier(first, second)
    if min(first.start_year, second.start_year) < DATINGS_DIFFER_BEFORE:
        return is_clearly_over_before(first, second, both_are_about=True)
    if first.end_year is None or second.end_year is None:
        return False
    years_apart = min(second.start_year - first.start_year, second.end_year - first.end_year)
    return years_apart >= YEARS_COUNTED_DIFFERENTLY and _starts_and_ends_earlier(first, second)


def _starts_and_ends_earlier(first: TimelineEntry, second: TimelineEntry) -> bool:
    """So neither is inside the other. "About" is ignored, as the dates of one book fit each other."""
    if YearPrecision.CENTURY in (first.precision, second.precision):
        # A century says too little about the years in it, so the first must be over when the second starts.
        return first.end_year is not None and first.end_year < second.start_year
    if first.start_year >= second.start_year:
        return False
    # With an end still unknown, only the starts can be compared.
    return first.end_year is None or second.end_year is None or first.end_year < second.end_year


def is_clearly_over_before(
    first: TimelineEntry,
    second: TimelineEntry,
    both_are_about: bool = False,
    years_between: int = YEARS_BETWEEN,
) -> bool:
    """Is `first` over well before `second` starts, also when the two are dated in different ways? Both have a
    start year. A time that is "about" or starts before 1000 BC is taken wide, and with `both_are_about` both
    are. A century counts whole. Without a known end it can't be told.
    """
    if first.end_year is None:
        return False
    return earliest_start(second, both_are_about) - latest_end(first, both_are_about) >= years_between


def earliest_start(entry: TimelineEntry, is_about: bool = False) -> int:
    """The year it may have started, at the earliest."""
    return entry.start_year - _years_of_doubt(entry, is_about)


def latest_end(entry: TimelineEntry, is_about: bool = False) -> int:
    """The year it may have been over, at the latest. It has an end."""
    return entry.end_year + _years_of_doubt(entry, is_about)


def _years_of_doubt(entry: TimelineEntry, is_about: bool) -> int:
    is_uncertain = entry.precision == YearPrecision.ABOUT or entry.start_year < DATINGS_DIFFER_BEFORE
    return YEARS_OF_ABOUT if is_about or is_uncertain else 0


def groups_of(entries: list[TimelineEntry]) -> list[list[TimelineEntry]]:
    """The things of each question, in order of time. `entries` are in the order they were read.

    A question is about one kind, and for people about one group: a king and a battle never share one, as most
    battles fall inside a reign.
    """
    alike: defaultdict[tuple[str, str], list[TimelineEntry]] = defaultdict(list)
    for entry in entries:
        if can_be_asked(entry):
            alike[entry.kind, simplified_text(entry.group_name)].append(entry)
    return [group for same in alike.values() for group in _cut_into_groups(in_clear_order(same))]


def can_be_asked(entry: TimelineEntry) -> bool:
    """Can a question show the words of the notes for when this was? Not when they hold its name, which is the
    answer, and not for a decade, which counts as its first year while its other years are just as right.
    """
    return (
        entry.start_year is not None
        and not contains_words(entry.when_text, entry.name)
        and not names_a_decade(entry.when_text)
    )


def in_clear_order(entries: list[TimelineEntry]) -> list[TimelineEntry]:
    """Those of `entries` of which every two have a clear order, in order of time. `entries` are in the order
    they were read.

    A year of the internet never pushes out one of the notes: those of the notes are chosen first, and then
    those of the internet that fit them.
    """
    from_notes = _without_clashes([entry for entry in entries if not entry.web_url])
    fitting = [
        entry for entry in entries if entry.web_url and not any(_clash(entry, one) for one in from_notes)
    ]
    staying = {*from_notes, *_without_clashes(fitting)}
    for entry in entries:
        if entry not in staying:
            logger.info("Left %r out of the questions, as its time has no clear order", entry.name)
    return sorted((entry for entry in entries if entry in staying), key=place_in_time)


def _without_clashes(entries: list[TimelineEntry]) -> set[TimelineEntry]:
    """Those of `entries` that are left when no two of them clash.

    As long as two do, the one that clashes with the most others leaves, so that an empire which spans all
    the others goes and not the others. Of several with as many, the one read last goes. Then each one that
    left but clashes with nothing that stayed comes back, in the order of reading.
    """
    clashing = _clashes_of(entries)
    staying = set(entries)
    while True:
        counts = [len(clashing[entry] & staying) if entry in staying else 0 for entry in entries]
        most = max(counts, default=0)
        if most == 0:
            break
        staying.remove(entries[max(index for index, count in enumerate(counts) if count == most)])

    for entry in entries:
        if not clashing[entry] & staying:
            staying.add(entry)
    return staying


def _clashes_of(entries: list[TimelineEntry]) -> dict[TimelineEntry, set[TimelineEntry]]:
    """For each of `entries`, the others that it can't be in a question with."""
    clashing: dict[TimelineEntry, set[TimelineEntry]] = {entry: set() for entry in entries}
    for one, other in combinations(entries, 2):
        if _clash(one, other):
            clashing[one].add(other)
            clashing[other].add(one)
    return clashing


def _clash(one: TimelineEntry, other: TimelineEntry) -> bool:
    # A question shows the words of the notes for each time, so those must differ, and must not name the
    # thing that another of the times belongs to.
    if simplified_text(one.when_text) == simplified_text(other.when_text):
        return True
    if contains_words(one.when_text, other.name) or contains_words(other.when_text, one.name):
        return True
    return not comes_before(one, other) and not comes_before(other, one)


def _cut_into_groups(things: list[TimelineEntry]) -> list[list[TimelineEntry]]:
    """Few things are one group. More are cut into groups that overlap, about one for every three things, with
    each thing in at least one.
    """
    if len(things) < FEWEST_IN_A_QUESTION:
        return []
    if len(things) <= MOST_IN_A_QUESTION:
        return [things]

    size = THINGS_IN_AN_OVERLAPPING_GROUP
    count = ceil((len(things) - 1) / (size - 1))
    starts = [number * (len(things) - size) // (count - 1) for number in range(count)]
    return [things[start : start + size] for start in starts]
