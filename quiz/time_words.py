"""What the words of a time mean, such as "the 14th century BC": the numbers in them, the era, and the years
that a number covers. Only words and numbers, without database or model. quiz/timeline.py uses it to check
what a model says about a time against the words of the notes.
"""

import re

from quiz.models import YearPrecision

# Years from here on are read as years by themselves, while "98 - 117" can be misread without "AD".
FIRST_YEAR_WITHOUT_AD = 1000
# The signs of the first and the last year. Years before Christ are negative.
ERA_SIGNS = {"BC": (-1, -1), "AD": (1, 1), "BC to AD": (-1, 1)}
# "BC", "BCE", "AD" or "CE" as a word of its own, or right after its year, in a text without dots.
ERA_WORD = re.compile(r"(?<![A-Za-z])(BCE?|AD|CE)(?![A-Za-z])")

# The comma in "10,000".
THOUSANDS_COMMA = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
# A stretch of time: "200 years later", or "200 years after the fall of Nineveh" up to the next comma.
STRETCH_OF_TIME = re.compile(
    r"\d+\s+(?:(?:hundred|thousand|million)\s+)?years?\s+(?:ago|later|earlier|(?:after|before)([^,;]*))",
    re.IGNORECASE,
)
# After "after" or "before", these make a year of it: "200 years before Christ", "before our era".
YEAR_ONE_WORDS = re.compile(r"\b(?:Christ(?:ian)?|era)\b", re.IGNORECASE)
# A range whose last year is cut short, such as "1914-18" or "1509/10".
SHORTENED_RANGE = re.compile(r"(\d{3,4})\s*[-–—/]\s*(\d{1,2})(?!\d)")
# "the 1840s" or "the mid-1840's".
DECADE = re.compile(r"\d0['’]?s(?![a-z])")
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


def numbers_meant(words: str) -> set[int]:
    """Every number that the words of a time can stand for, such as both 1914 and 1918 in "1914-18"."""
    digits = THOUSANDS_COMMA.sub("", words)
    written = {int(number) for number in re.findall(r"\d+", digits)}
    completed = {int(first[: -len(last)] + last) for first, last in SHORTENED_RANGE.findall(digits)}
    return written | completed | ordinals_in(words)


def ordinals_in(words: str) -> set[int]:
    """The numbers written as a place in a row, such as "5th" or "fifth"."""
    lowered = words.lower()
    in_digits = {int(number) for number in ORDINAL_IN_DIGITS.findall(lowered)}
    found_words = re.findall(r"(?:twenty[- ])?[a-z]+", lowered)
    in_words = {NUMBER_OF_ORDINAL_WORD.get(word.replace(" ", "-")) for word in found_words} - {None}
    return in_digits | in_words


def written_era(words: str) -> str | None:
    """The key of ERA_SIGNS for the words such as "BC" in the text, or None when it has none."""
    eras = {"BC" if word[0] == "B" else "AD" for word in ERA_WORD.findall(words.replace(".", ""))}
    if len(eras) == 2:
        return "BC to AD"
    return eras.pop() if eras else None


def says_common_era(words: str) -> bool:
    """Whether the text writes "BCE" or "CE", and not "BC" and "AD"."""
    return any(word.endswith("CE") for word in ERA_WORD.findall(words.replace(".", "")))


def number_follows_era(words: str) -> bool:
    """Whether the words go on with a number after their last "BC" or "AD", as "from 27 BC to 14" does."""
    parts = ERA_WORD.split(words.replace(".", ""))
    return len(parts) > 1 and bool(numbers_meant(parts[-1]))


def numbers_of_a_stretch(words: str) -> set[int]:
    """The numbers in a stretch of time, none of which is a year: both in "200 years after 1066"."""
    numbers = set()
    for stretch in STRETCH_OF_TIME.finditer(THOUSANDS_COMMA.sub("", words)):
        counted_from = stretch[1] or ""
        if not YEAR_ONE_WORDS.search(counted_from):
            numbers |= numbers_meant(stretch[0])
    return numbers


def names_a_decade(words: str) -> bool:
    return DECADE.search(words) is not None


def words_for_years(start: int, end: int | None, era: str, precision: str) -> str:
    """The words the app writes for years that are not from the notes, such as "c 1808 - 1776 BC". `start` and
    `end` are years without a sign; `era` is a key of ERA_SIGNS. The era is written after the years.
    """
    if era == "BC to AD" and end is not None:
        words = f"{start} BC - {end} AD"
    else:
        words = str(start) if end in (None, start) else f"{start} - {end}"
        if era != "AD":
            words += " BC"
        elif start < FIRST_YEAR_WITHOUT_AD:
            words += " AD"
    about = "c " if precision == YearPrecision.ABOUT else ""
    since = "from " if end is None else ""
    return f"{since}{about}{words}"


def in_common_era_words(words: str) -> str:
    """The words of words_for_years() with "BCE" and "CE" for "BC" and "AD"."""
    return words.replace("BC", "BCE").replace("AD", "CE")


def first_and_last_year(number: int, sign: int, precision: str) -> tuple[int, int]:
    """What a number of the notes covers: one year, or the hundred years of a century."""
    if precision != YearPrecision.CENTURY:
        return sign * number, sign * number
    first, last = sorted([sign * ((number - 1) * 100 + 1), sign * number * 100])
    return first, last
