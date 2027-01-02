"""The rules of the questions about two topics, without database or model: which things of their timelines can
be in one, and which of them it asks.

Two books may date things differently. So what a question tells apart must be clearly apart (see
is_clearly_over_before in ordering.py).
"""

from quiz.models import TimelineEntry, TimelineKind, YearPrecision
from quiz.notes.texts import simplified_text
from quiz.timeline.entries import PEOPLE_KINDS, merged_entries
from quiz.timeline.ordering import can_be_asked, earliest_start, is_clearly_over_before, latest_end
from quiz.timeline.time_words import first_and_last_year, names_a_decade, numbers_meant, ordinals_in

# "What came first?" asks this many things of each of the two topics.
THINGS_PER_TOPIC = 2
WRONG_CHOICES = 3
# "Around the same time": the further back, the wider "the same time" is. The right one may be 1 year away for
# every 50 years ago, and always 10.
FEWEST_YEARS_AROUND = 10
YEARS_AGO_PER_YEAR_AROUND = 50
# "Years ago" are counted from this year, so that the same notes give the same questions in any year.
YEARS_AGO_FROM = 2000
# How much further away than the right one a wrong one is at least. It is never around the same time either.
YEARS_FURTHER = 50
# A shorter word of a person's name, such as "the" or "III", does not say who is meant.
FEWEST_LETTERS_OF_A_NAME = 4

Things = tuple[TimelineEntry, ...]
# How many things a row of them has of the one topic and of the other.
Counts = tuple[int, int]


def things_for_both(
    entries: list[TimelineEntry], entries_of_other: list[TimelineEntry]
) -> list[TimelineEntry]:
    """Those of `entries` that can be in a question with things of the other topic, each thing once, in order
    of time. `entries_of_other` are all that the other topic has.
    """
    people = [_spaced_name(other) for other in entries_of_other if other.kind in PEOPLE_KINDS]
    the_rest = [_spaced_name(other) for other in entries_of_other if other.kind not in PEOPLE_KINDS]
    return [
        entry
        for entry in merged_entries(entries)
        if entry.end_year is not None
        and can_be_asked(entry)
        and not _says_its_time(entry)
        and not _is_named_in_the_other(entry, people, the_rest)
    ]


def _says_its_time(entry: TimelineEntry) -> bool:
    """Such as "The crisis of the 14th century", or "Crisis of the Third Century" for the years 235 to 284."""
    if numbers_meant(entry.name) & numbers_meant(entry.when_text) or names_a_decade(entry.name):
        return True
    centuries = ordinals_in(entry.name) if "centur" in entry.name.lower() else set()
    spans = [
        first_and_last_year(number, sign, YearPrecision.CENTURY) for number in centuries for sign in (-1, 1)
    ]
    return any(first <= year <= last for first, last in spans for year in (entry.start_year, entry.end_year))


def _is_named_in_the_other(entry: TimelineEntry, people: list[str], the_rest: list[str]) -> bool:
    """Would the name leave open which topic is meant, or give an answer away? A person or another thing is
    named whole or in part by one of the same sort, such as "Cyrus" and "Cyrus the Great". An event or a
    period also by a word of a person's name, as "Xerxes burns Athens" is by "Xerxes I". The person is not.
    """
    name = _spaced_name(entry)
    is_person = entry.kind in PEOPLE_KINDS
    if any(name in other or other in name for other in (people if is_person else the_rest)):
        return True
    words = {word for word in name.split() if len(word) >= FEWEST_LETTERS_OF_A_NAME}
    return not is_person and any(words & set(person.split()) for person in people)


def _spaced_name(entry: TimelineEntry) -> str:
    # With the spaces around it, only whole words match.
    return f" {simplified_text(entry.name)} "


# --- What came first? -----------------------------------------------------------------------------


def closest_four(things: list[TimelineEntry], other_things: list[TimelineEntry]) -> list[TimelineEntry]:
    """Two of `things` and two of `other_things`, each clearly over before the next one starts, in order of
    time. Of all such fours, one with the fewest years from the internet, and of those the one with the
    shortest time from its first to its last. [] when there is none.

    Trying every four would take far too long. So the things are gone through by when they start, and for
    every mix of the two topics only the best row of things that are over by then is kept.

    An example, with A (100 to 110) and B (300 to 310) of `things`, and C (150 to 160) and D (200 to 210) of
    `other_things`. A starts first and is a row of its own, with the counts (1, 0): one thing of the first
    topic, none of the other. When C starts, A is over: `over_count` is 1, and `over` has that row under
    (1, 0). C can follow it, which gives the row A, C under (1, 1). In the same way D gives A, C, D under
    (1, 2), and B then A, C, D, B under (2, 2): a four.
    """
    is_first_topic = set(things)
    by_start = sorted([*things, *other_things], key=earliest_start)
    by_end = sorted(by_start, key=latest_end)
    # The best rows that end with a thing, and the best of those that are over.
    rows_ending_with: dict[TimelineEntry, dict[Counts, Things]] = {}
    over: dict[Counts, Things] = {}
    over_count = 0
    fours = []
    for thing in by_start:
        while over_count < len(by_end) and is_clearly_over_before(by_end[over_count], thing):
            for counts, row in rows_ending_with[by_end[over_count]].items():
                _keep_the_better(over, counts, row)
            over_count += 1

        own = (1, 0) if thing in is_first_topic else (0, 1)
        rows = {own: (thing,)}
        for counts, row in over.items():
            longer = (counts[0] + own[0], counts[1] + own[1])
            if max(longer) <= THINGS_PER_TOPIC and all(_can_share_a_question(one, thing) for one in row):
                _keep_the_better(rows, longer, (*row, thing))
        rows_ending_with[thing] = rows
        if four := rows.get((THINGS_PER_TOPIC, THINGS_PER_TOPIC)):
            fours.append(four)

    best = min(fours, key=lambda four: (_searched(four), four[-1].end_year - four[0].start_year), default=())
    return list(best)


def _can_share_a_question(one: TimelineEntry, other: TimelineEntry) -> bool:
    """A question has each name and each time once. One person can be in a topic as ruling and as living."""
    same_name = simplified_text(one.name) == simplified_text(other.name)
    return not same_name and simplified_text(one.when_text) != simplified_text(other.when_text)


def _keep_the_better(rows: dict[Counts, Things], counts: Counts, row: Things) -> None:
    """The better row has fewer years from the internet, and then starts later, so that it stays short."""

    def worse(one: Things) -> tuple[int, int]:
        return _searched(one), -one[0].start_year

    if counts not in rows or worse(row) < worse(rows[counts]):
        rows[counts] = row


def _searched(things: Things) -> int:
    return sum(bool(thing.web_url) for thing in things)


# --- Around the same time -------------------------------------------------------------------------


def same_time_choices(
    asked: TimelineEntry, may_be_right: list[TimelineEntry], others: list[TimelineEntry]
) -> list[TimelineEntry]:
    """For a question about what there was around the time of `asked`: the right one, out of `may_be_right`,
    and then three wrong ones, out of `others`, all of one kind. [] when the other topic does not have them.

    Of those that fit, years of the notes are taken before years from the internet, and then the closest. A
    wrong one is further from `asked` than the right one and than "around" reaches, so what is in between is
    never a choice.
    """
    if asked.precision == YearPrecision.CENTURY:
        return []

    def preference(one: TimelineEntry) -> tuple[bool, int]:
        return bool(one.web_url), _years_apart(asked, one)

    for kind in TimelineKind:
        right = [one for one in may_be_right if one.kind == kind and _is_around(asked, one)]
        # Looked at first, as most kinds have no right one, and then the others don't matter.
        if not right:
            continue
        best = min(right, key=preference)
        gap = max(_years_apart(asked, best) + YEARS_FURTHER, YEARS_FURTHER, _years_around(asked) + 1)
        wrong = [one for one in others if one.kind == kind and _is_apart(asked, one, gap)]
        if len(wrong) >= WRONG_CHOICES:
            return [best, *sorted(wrong, key=preference)[:WRONG_CHOICES]]
    return []


def _years_around(asked: TimelineEntry) -> int:
    """How far from `asked` is still around its time."""
    years_ago = YEARS_AGO_FROM - asked.start_year
    return max(years_ago // YEARS_AGO_PER_YEAR_AROUND, FEWEST_YEARS_AROUND)


def _is_around(asked: TimelineEntry, one: TimelineEntry) -> bool:
    return one.precision != YearPrecision.CENTURY and _years_apart(asked, one) <= _years_around(asked)


def _is_apart(one: TimelineEntry, other: TimelineEntry, years: int) -> bool:
    """Is one of the two clearly over at least `years` before the other starts?"""
    return is_clearly_over_before(one, other, years_between=years) or is_clearly_over_before(
        other, one, years_between=years
    )


def _years_apart(one: TimelineEntry, other: TimelineEntry) -> int:
    """From the end of the earlier to the start of the later one. Below 0 by the years that they share."""
    return max(one.start_year, other.start_year) - min(one.end_year, other.end_year)
