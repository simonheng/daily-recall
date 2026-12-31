"""The rules of the timeline, without database or model: which things that a model read in notes are kept, and
how they are listed.

A thing is a person, an event or a period. What it says about the time has to be in its quote, and its quote
in the notes, so that no year comes from the model's own knowledge. Where the words of the time and the model
differ, the words win.
"""

import logging
import re
from collections import defaultdict
from dataclasses import dataclass

from quiz.models import TimelineEntry, TimelineKind, YearPrecision
from quiz.notes.texts import contains_words, passage_quoted, simplified_text

logger = logging.getLogger(__name__)

PEOPLE_KINDS = (TimelineKind.RULED, TimelineKind.LIVED, TimelineKind.WORKED)
# The signs of the first and the last year. Years before Christ are negative.
ERA_SIGNS = {"BC": (-1, -1), "AD": (1, 1), "BC to AD": (-1, 1)}
# "BC", "BCE", "AD" or "CE" as a word of its own, or right after its year, in a text without dots.
ERA_WORD = re.compile(r"(?<![A-Za-z])(BCE?|AD|CE)(?![A-Za-z])")

# The comma in "10,000".
THOUSANDS_COMMA = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
# A range whose last year is cut short, such as "1914-18" or "1509/10".
SHORTENED_RANGE = re.compile(r"(\d{3,4})\s*[-–—/]\s*(\d{1,2})(?!\d)")
ORDINAL_IN_DIGITS = re.compile(r"(\d+)(?:st|nd|rd|th)(?![a-z])")
ORDINALS_UP_TO_NINTH = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth"]
ORDINAL_WORDS = [
    *ORDINALS_UP_TO_NINTH,
    "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth",
    "eighteenth", "nineteenth", "twentieth",
    *[f"twenty-{ordinal}" for ordinal in ORDINALS_UP_TO_NINTH],
    "thirtieth",
]  # fmt: skip
NUMBER_OF_ORDINAL_WORD = {word: number for number, word in enumerate(ORDINAL_WORDS, start=1)}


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
    if kind == TimelineKind.EVENT and _numbers_meant(name) & {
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
    return Years(when_text, start_year, end_year, precision)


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
    if not numbers <= _numbers_meant(when_text):
        raise UnusableThingError("a year is not in its time")
    if precision not in list(YearPrecision):
        raise UnusableThingError("unknown precision")
    if precision != YearPrecision.CENTURY and numbers & _ordinals_in(when_text):
        raise UnusableThingError('a number such as "5th" that is not marked as a century')


def _era_signs(when_text: str, model_era: object) -> tuple[int, int]:
    """The signs of the first and the last year. The model's "era" counts only when the words of the time have
    none, as in notes in another language.
    """
    written = {"BC" if word[0] == "B" else "AD" for word in ERA_WORD.findall(when_text.replace(".", ""))}
    if len(written) == 2:
        return ERA_SIGNS["BC to AD"]
    if written:
        return ERA_SIGNS[written.pop()]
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
    start_year = _first_and_last_year(start, start_sign, precision)[0]
    end_year = None if end is None else _first_and_last_year(end, end_sign, precision)[1]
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


def _first_and_last_year(number: int, sign: int, precision: str) -> tuple[int, int]:
    """What a number of the notes covers: one year, or the hundred years of a century."""
    if precision != YearPrecision.CENTURY:
        return sign * number, sign * number
    first, last = sorted([sign * ((number - 1) * 100 + 1), sign * number * 100])
    return first, last


def _numbers_meant(words: str) -> set[int]:
    """Every number that the words of a time can stand for, such as both 1914 and 1918 in "1914-18"."""
    digits = THOUSANDS_COMMA.sub("", words)
    written = {int(number) for number in re.findall(r"\d+", digits)}
    completed = {int(first[: -len(last)] + last) for first, last in SHORTENED_RANGE.findall(digits)}
    return written | completed | _ordinals_in(words)


def _ordinals_in(words: str) -> set[int]:
    """The numbers written as a place in a row, such as "5th" or "fifth"."""
    lowered = words.lower()
    in_digits = {int(number) for number in ORDINAL_IN_DIGITS.findall(lowered)}
    found_words = re.findall(r"(?:twenty[- ])?[a-z]+", lowered)
    in_words = {NUMBER_OF_ORDINAL_WORD.get(word.replace(" ", "-")) for word in found_words} - {None}
    return in_digits | in_words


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
