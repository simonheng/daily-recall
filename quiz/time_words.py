"""What the words of a time mean, such as "the 14th century BC": the numbers in them, the era, and the years
that a number covers. Only words and numbers, without database or model. quiz/timeline.py uses it to check
what a model says about a time against the words of the notes.
"""

import re

from quiz.models import YearPrecision

# The signs of the first and the last year. Years before Christ are negative.
ERA_SIGNS = {"BC": (-1, -1), "AD": (1, 1), "BC to AD": (-1, 1)}
# "BC", "BCE", "AD" or "CE" as a word of its own, or right after its year, in a text without dots.
ERA_WORD = re.compile(r"(?<![A-Za-z])(BCE?|AD|CE)(?![A-Za-z])")

# The comma in "10,000".
THOUSANDS_COMMA = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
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


def names_a_decade(words: str) -> bool:
    return DECADE.search(words) is not None


def first_and_last_year(number: int, sign: int, precision: str) -> tuple[int, int]:
    """What a number of the notes covers: one year, or the hundred years of a century."""
    if precision != YearPrecision.CENTURY:
        return sign * number, sign * number
    first, last = sorted([sign * ((number - 1) * 100 + 1), sign * number * 100])
    return first, last
