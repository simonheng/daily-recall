"""The rules of the timeline, without database or model: which things that a model read in notes are kept, how
they are listed, and which of them a question puts in order.

A thing is a person, an event or a period. What it says about the time has to be in its quote, and its quote
in the notes, so that no year comes from the model's own knowledge. Where the words of the time and the model
differ, the words win.
"""

import logging
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from math import ceil

from quiz.models import TimelineEntry, TimelineKind, YearPrecision
from quiz.notes.texts import contains_words, passage_quoted, simplified_text
from quiz.time_words import (
    ERA_SIGNS,
    first_and_last_year,
    names_a_decade,
    numbers_meant,
    ordinals_in,
    written_era,
)

logger = logging.getLogger(__name__)

PEOPLE_KINDS = (TimelineKind.RULED, TimelineKind.LIVED, TimelineKind.WORKED)

# A question puts 3 to 5 things in order. A longer list is cut into groups of 4 that overlap.
FEWEST_IN_A_QUESTION = 3
MOST_IN_A_QUESTION = 5
THINGS_IN_AN_OVERLAPPING_GROUP = 4


class UnusableThingError(Exception):
    """A thing from the model that the app does not keep. The message says why."""


@dataclass(frozen=True)
class Years:
    when_text: str = ""
    start_year: int | None = None
    end_year: int | None = None
    precision: str = YearPrecision.YEAR


def checked_entry(thing: object, notes: str) -> TimelineEntry:
    """The entry for a thing as the model wrote it, not saved yet. `notes` are the ones the model got.

    Raises UnusableThingError when the thing is incomplete, or says more than its quote of the notes.
    """
    if not isinstance(thing, dict):
        raise UnusableThingError("not an object")
    kind = thing.get("kind")
    if kind not in list(TimelineKind):
        raise UnusableThingError("unknown kind")
    name = _one_line(thing.get("name"))
    if not name:
        raise UnusableThingError("no name")
    quote = passage_quoted(_one_line(thing.get("quote")), notes)
    if quote is None:
        raise UnusableThingError("its quote is not in the notes")
    # A model may name an event in its own words, but a person or a period is called what the notes call it.
    if kind != TimelineKind.EVENT and not contains_words(quote, name):
        raise UnusableThingError("its quote does not name it")

    years = _checked_years(thing, kind, quote)
    if kind == TimelineKind.EVENT and numbers_meant(name) & {
        _number(thing.get("start")),
        _number(thing.get("end")),
    }:
        # A question about its time would give the answer away.
        raise UnusableThingError("its name has its year")
    return TimelineEntry(
        kind=kind,
        group_name=_one_line(thing.get("group")) if kind in PEOPLE_KINDS else "",
        name=name,
        when_text=years.when_text,
        start_year=years.start_year,
        end_year=years.end_year,
        precision=years.precision,
        quote=quote,
    )


def _checked_years(thing: dict, kind: str, quote: str) -> Years:
    """The thing's years. For a century, its "start" and "end" are the numbers of centuries."""
    start, end = _number(thing.get("start")), _number(thing.get("end"))
    if start is None:
        _refuse_missing_start(kind, end)
        return Years()

    when_text, precision = _one_line(thing.get("when")), thing.get("precision")
    _check_words_of_time(when_text, quote, {start, end} - {None}, precision)
    signs = _era_signs(when_text, thing.get("era"))
    start_year, end_year = _signed_years(start, end, signs, kind, precision)
    return Years(_without_leading_in(when_text), start_year, end_year, precision)


def _without_leading_in(when_text: str) -> str:
    """ "879" for "In 879", so that the times of a question look alike."""
    return when_text[3:] if when_text.lower().startswith("in ") else when_text


def _refuse_missing_start(kind: str, end: int | None) -> None:
    """Only a person or a period that the notes give no year at all is kept without one."""
    if end is not None:
        # Saying that the notes give no year would be wrong.
        raise UnusableThingError("only the year it ended")
    if kind == TimelineKind.EVENT:
        raise UnusableThingError("an event without a year")


def _check_words_of_time(when_text: str, quote: str, numbers: set[int], precision: object) -> None:
    """The time must be in the quote, and `numbers`, the model's "start" and "end", must be in the time."""
    if not contains_words(quote, when_text):
        raise UnusableThingError("its quote does not have its time")
    if "millenni" in when_text.lower():
        raise UnusableThingError("a millennium, which the timeline has no place for")
    if not numbers <= numbers_meant(when_text):
        raise UnusableThingError("a year is not in its time")
    if precision not in list(YearPrecision):
        raise UnusableThingError("unknown precision")
    if precision != YearPrecision.CENTURY and numbers & ordinals_in(when_text):
        raise UnusableThingError('a number such as "5th" that is not marked as a century')


def _era_signs(when_text: str, model_era: object) -> tuple[int, int]:
    """The signs of the first and the last year. The model's "era" counts only when the words of the time have
    none, as in notes in another language.
    """
    written = written_era(when_text)
    if written:
        return ERA_SIGNS[written]
    if model_era not in list(ERA_SIGNS):
        raise UnusableThingError("unknown era")
    return ERA_SIGNS[model_era]


def _signed_years(
    start: int, end: int | None, signs: tuple[int, int], kind: str, precision: str
) -> tuple[int, int | None]:
    """The first and the last year, negative before Christ. The last one is None while it is unknown."""
    start_sign, end_sign = signs
    # An event is over in the year it happened, and one century is named by its number alone.
    if end is None and (kind == TimelineKind.EVENT or precision == YearPrecision.CENTURY):
        end, end_sign = start, start_sign
    start_year = first_and_last_year(start, start_sign, precision)[0]
    end_year = None if end is None else first_and_last_year(end, end_sign, precision)[1]
    if end_year is not None and end_year < start_year:
        raise UnusableThingError("it ends before it starts")
    return start_year, end_year


def _number(value: object) -> int | None:
    """A year or the number of a century as the model wrote it, or None when it wrote nothing."""
    text = str(value).strip()
    if not text:
        return None
    if not text.isdecimal() or int(text) == 0:
        raise UnusableThingError("not a year")
    return int(text)


def _one_line(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def merged_entries(entries: list[TimelineEntry]) -> list[TimelineEntry]:
    """Each thing once, in order of time, those without a year last.

    The same name and kind is the same thing. One that gets different years is left out, as it is not clear
    which of them are right.
    """
    by_thing: defaultdict[tuple[str, str], list[TimelineEntry]] = defaultdict(list)
    for entry in entries:
        by_thing[simplified_text(entry.name), entry.kind].append(entry)
    merged = [one for same in by_thing.values() if (one := _one_of(same)) is not None]
    dated_people = {
        simplified_text(entry.name)
        for entry in entries
        if entry.kind in PEOPLE_KINDS and entry.start_year is not None
    }
    listed = [one for one in merged if not _is_dated_as_another_person(one, dated_people)]
    return sorted(listed, key=_place_in_time)


def _is_dated_as_another_person(entry: TimelineEntry, dated_people: set[str]) -> bool:
    """A person without years of this kind, such as when they ruled, but with years of another, such as when
    they lived. Listing them as without a year would have their years looked up again.
    """
    return (
        entry.start_year is None
        and entry.kind in PEOPLE_KINDS
        and simplified_text(entry.name) in dated_people
    )


def _one_of(same: list[TimelineEntry]) -> TimelineEntry | None:
    """The entry that stands for these, which are all about one thing. None when their years differ."""
    dated = [entry for entry in same if entry.start_year is not None]
    if not dated:
        return same[0]
    # A century and exact years do not differ: the exact ones only say more.
    exact = [entry for entry in dated if entry.precision != YearPrecision.CENTURY]
    dated = exact or dated
    starts = {entry.start_year for entry in dated}
    # An unknown end is not a different one.
    ends = {entry.end_year for entry in dated if entry.end_year is not None}
    if len(starts) > 1 or len(ends) > 1:
        logger.info("Left %r out of the timeline, as the notes give it different years", same[0].name)
        return None
    return next((entry for entry in dated if entry.end_year is not None), dated[0])


def _place_in_time(entry: TimelineEntry) -> tuple[bool, int, int, str]:
    return entry.start_year is None, entry.start_year or 0, entry.end_year or 0, entry.name


# --- What a question puts in order ----------------------------------------------------------------


def comes_before(first: TimelineEntry, second: TimelineEntry) -> bool:
    """Does `first` clearly come before `second`? It starts earlier and ends earlier, so neither is inside the
    other. Both have a start year. "About" is ignored, as the dates of one book fit each other.
    """
    if YearPrecision.CENTURY in (first.precision, second.precision):
        # A century says too little about the years in it, so the first must be over when the second starts.
        return first.end_year is not None and first.end_year < second.start_year
    if first.start_year >= second.start_year:
        return False
    # With an end still unknown, only the starts can be compared.
    return first.end_year is None or second.end_year is None or first.end_year < second.end_year


def groups_of(entries: list[TimelineEntry]) -> list[list[TimelineEntry]]:
    """The things of each question, in order of time. `entries` are in the order they were read.

    A question is about one kind, and for people about one group: a king and a battle never share one, as most
    battles fall inside a reign.
    """
    alike: defaultdict[tuple[str, str], list[TimelineEntry]] = defaultdict(list)
    for entry in entries:
        if _can_be_asked(entry):
            alike[entry.kind, simplified_text(entry.group_name)].append(entry)
    return [group for same in alike.values() for group in _cut_into_groups(in_clear_order(same))]


def _can_be_asked(entry: TimelineEntry) -> bool:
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

    As long as two don't, the one that clashes with the most others leaves, so that an empire which spans all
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
        elif entry not in staying:
            logger.info("Left %r out of the questions, as its time has no clear order", entry.name)
    return sorted((entry for entry in entries if entry in staying), key=_place_in_time)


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
