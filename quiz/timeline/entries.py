"""One list out of many entries, without database or model: each thing once, in order of time, which things to
look up on the internet, and what a search found for them.

People and periods that the notes give no year can get years from a page that a search of the internet found.
Those keep the link to it, and never take the place of a year of the notes.
"""

import logging
from collections import defaultdict

from quiz.models import TimelineEntry, TimelineKind, YearPrecision
from quiz.notes.texts import simplified_text
from quiz.timeline.time_words import says_common_era

logger = logging.getLogger(__name__)

PEOPLE_KINDS = (TimelineKind.RULED, TimelineKind.LIVED, TimelineKind.WORKED)


def thing_key(name: str, kind: str) -> tuple[str, str]:
    """What tells things apart: the same name and kind is the same thing."""
    return simplified_text(name), kind


def merged_entries(entries: list[TimelineEntry]) -> list[TimelineEntry]:
    """Each thing once, in order of time, those without a year last.

    The same name and kind is the same thing. One that gets different years is left out, as it is not clear
    which of them are right. A year of the notes counts before one of the internet.
    """
    by_thing: defaultdict[tuple[str, str], list[TimelineEntry]] = defaultdict(list)
    for entry in entries:
        by_thing[thing_key(entry.name, entry.kind)].append(entry)
    merged = [one for same in by_thing.values() if (one := _one_of(same)) is not None]
    dated_people = {
        simplified_text(entry.name)
        for entry in entries
        if entry.kind in PEOPLE_KINDS and entry.start_year is not None
    }
    listed = [one for one in merged if not _is_dated_as_another_person(one, dated_people)]
    return sorted(listed, key=place_in_time)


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
    dated = [entry for entry in dated if not entry.web_url] or dated
    # A century and exact years do not differ: the exact ones only say more.
    exact = [entry for entry in dated if entry.precision != YearPrecision.CENTURY]
    dated = exact or dated
    starts = {entry.start_year for entry in dated}
    # An unknown end is not a different one.
    ends = {_known_end(entry) for entry in dated} - {None}
    if len(starts) > 1 or len(ends) > 1:
        logger.info("Left %r out of the timeline, as the notes give it different years", same[0].name)
        return None
    return next((entry for entry in dated if _known_end(entry) is not None), dated[0])


def _known_end(entry: TimelineEntry) -> int | None:
    # An event of one year may be named by the year it began in, also when other notes say when it was over.
    if entry.kind == TimelineKind.EVENT and entry.end_year == entry.start_year:
        return None
    return entry.end_year


def place_in_time(entry: TimelineEntry) -> tuple[bool, int, int, str]:
    return entry.start_year is None, entry.start_year or 0, entry.end_year or 0, entry.name


# --- Years from the internet ----------------------------------------------------------------------


def things_to_look_up(entries: list[TimelineEntry]) -> list[TimelineEntry]:
    """The people and periods of the list that have no year and were never looked up, in the order they were
    read. `entries` are in that order too.
    """
    asked_before = {thing_key(entry.name, entry.kind) for entry in entries if entry.looked_up}
    undated = [
        entry
        for entry in merged_entries(entries)
        if entry.start_year is None and thing_key(entry.name, entry.kind) not in asked_before
    ]
    return sorted(undated, key=entries.index)


def copy_lookups(entries: list[TimelineEntry], looked_up: list[TimelineEntry]) -> None:
    """Give those of `entries` that have no year what was looked up for the same thing in `looked_up`: that it
    was, and the years when some were found. `looked_up` are the rows of a search, or the entries that the
    topic has, so that new notes don't have a thing looked up again.
    """
    by_thing = {thing_key(one.name, one.kind): one for one in looked_up if one.looked_up}
    for entry in entries:
        known = by_thing.get(thing_key(entry.name, entry.kind))
        if known is None or entry.start_year is not None:
            continue
        entry.looked_up = True
        if known.web_url:
            entry.when_text = known.when_text
            entry.start_year, entry.end_year = known.start_year, known.end_year
            entry.precision = known.precision
            entry.web_url, entry.web_title = known.web_url, known.web_title


def uses_common_era(entries: list[TimelineEntry]) -> bool:
    """Whether a time of the notes says "BCE" or "CE", so that the words of the app do too."""
    return any(says_common_era(entry.when_text) for entry in entries if not entry.web_url)
