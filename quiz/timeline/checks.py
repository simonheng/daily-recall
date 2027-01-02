"""What is kept of what a model wrote about a thing and its years, without database or model.

A thing is a person, an event or a period. What it says about the time has to be in its quote, and its quote
in the notes, so that no year comes from the model's own knowledge. Where the words of the time and the model
differ, the words win. Years from a search of the internet are checked less strictly: they must be in the
words that the model gives of the page, which the app can't check against the page.
"""

from dataclasses import dataclass

from quiz.models import TimelineEntry, TimelineKind, YearPrecision
from quiz.notes.texts import contains_words, one_line, passage_quoted
from quiz.timeline.entries import PEOPLE_KINDS
from quiz.timeline.time_words import (
    ERA_SIGNS,
    first_and_last_year,
    number_follows_era,
    numbers_meant,
    numbers_of_a_stretch,
    ordinals_in,
    words_for_years,
    written_era,
)

LAST_CENTURY = 21
# A search is asked for years only. A century is left to the notes, which say it in their own words.
PRECISIONS_OF_A_SEARCH = (YearPrecision.YEAR, YearPrecision.ABOUT)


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
    name = _text_on_one_line(thing.get("name"))
    if not name:
        raise UnusableThingError("no name")
    quote = passage_quoted(_text_on_one_line(thing.get("quote")), notes)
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
        group_name=_text_on_one_line(thing.get("group")) if kind in PEOPLE_KINDS else "",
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

    when_text, precision = _text_on_one_line(thing.get("when")), thing.get("precision")
    _check_words_of_time(when_text, quote, {start, end} - {None}, precision)
    signs = _era_signs(when_text, thing.get("era"))
    start_year, end_year = _signed_years(start, end, signs, kind, precision)
    return Years(_without_leading_in(when_text), start_year, end_year, precision)


def _without_leading_in(when_text: str) -> str:
    """ "879" for "In 879", so that the times of a question look alike."""
    lowered = when_text.lower()
    # Of "in or around 879", the "in" is part of what is said.
    if lowered.startswith("in ") and not lowered.startswith("in or "):
        return when_text[3:]
    return when_text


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
    if numbers & numbers_of_a_stretch(when_text):
        raise UnusableThingError("a stretch of time, not a year")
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
    # In "from 27 BC to 14", the one era word is for the first year alone.
    if written == "BC" and model_era == "BC to AD" and number_follows_era(when_text):
        return ERA_SIGNS[model_era]
    if written:
        return ERA_SIGNS[written]
    if model_era not in list(ERA_SIGNS):
        raise UnusableThingError("unknown era")
    return ERA_SIGNS[model_era]


def _signed_years(
    start: int, end: int | None, signs: tuple[int, int], kind: str, precision: str
) -> tuple[int, int | None]:
    """The first and the last year, negative before Christ. The last one is None while it is unknown."""
    if precision == YearPrecision.CENTURY:
        _check_centuries(start, end, signs)
    start_sign, end_sign = signs
    # An event is over in the year it happened, and one century is named by its number alone.
    if end is None and (kind == TimelineKind.EVENT or precision == YearPrecision.CENTURY):
        end, end_sign = start, start_sign
    start_year = first_and_last_year(start, start_sign, precision)[0]
    end_year = None if end is None else first_and_last_year(end, end_sign, precision)[1]
    if end_year is not None and end_year < start_year:
        raise UnusableThingError("it ends before it starts")
    return start_year, end_year


def _check_centuries(start: int, end: int | None, signs: tuple[int, int]) -> None:
    if max(start, end or start) > LAST_CENTURY:
        # Such as "the 1800s", which is no century.
        raise UnusableThingError("a century above 21")
    if end is None and signs == ERA_SIGNS["BC to AD"]:
        raise UnusableThingError("a century from BC to AD without its end")


def looked_up_years(thing: dict, kind: str) -> Years:
    """The years that a model found on the internet for a thing of this kind, with the words of the app for
    them (see words_for_years). Raises UnusableThingError.

    Checked less strictly than those of the notes: they must be in the words that the model gives of the page,
    which the app can't check against the page.
    """
    start, end = _number(thing.get("start")), _number(thing.get("end"))
    if start is None:
        raise UnusableThingError("no year")
    precision, era = thing.get("precision"), thing.get("era")
    if precision not in PRECISIONS_OF_A_SEARCH:
        raise UnusableThingError("unknown precision")
    if era not in list(ERA_SIGNS):
        raise UnusableThingError("unknown era")
    _check_words_of_page(_text_on_one_line(thing.get("page_quote")), {start, end} - {None})
    start_year, end_year = _signed_years(start, end, ERA_SIGNS[era], kind, precision)
    return Years(words_for_years(start, end, era, precision), start_year, end_year, precision)


def _check_words_of_page(page_quote: str, numbers: set[int]) -> None:
    """A model can know years itself and put just any page of its search next to them. So it has to give the
    words of the page that say them. The app never sees the page, so it can't check that they are on it, and
    neither saves nor shows them.
    """
    if not page_quote:
        raise UnusableThingError("no words of the page")
    if not numbers <= numbers_meant(page_quote):
        raise UnusableThingError("a year is not in the words of the page")


def _number(value: object) -> int | None:
    """A year or the number of a century as the model wrote it, or None when it wrote nothing."""
    text = str(value).strip()
    if not text:
        return None
    if not text.isdecimal() or int(text) == 0:
        raise UnusableThingError("not a year")
    return int(text)


def _text_on_one_line(value: object) -> str:
    return one_line(value) if isinstance(value, str) else ""
