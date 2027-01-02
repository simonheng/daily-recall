"""The questions about two topics, "What came first?" and "Around the same time": which things of their
timelines can be in one, what such a card holds, that nothing is asked twice, and how it is played.
"""

import threading
import time

import pytest
from sqlalchemy import select

from quiz.cards.editing import CardEditError, card_edit_from, update_card
from quiz.cards.states import remove_card
from quiz.db import init_db, make_engine, make_session_factory
from quiz.generation import timeline_job
from quiz.generation.timeline_job import add_timeline_cards, run_timeline
from quiz.generation.timeline_questions import new_timeline_cards
from quiz.library import (
    delete_note_source,
    delete_topic,
    reset_source_for_regeneration,
)
from quiz.llm.mock import MockProvider
from quiz.llm.timeline import TIMELINE_SYSTEM_PROMPT
from quiz.models import Card, NoteSource, TimelineEntry, Topic
from quiz.preferences import save_preferences
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import load_content
from quiz.timeline.between_topics import closest_four, same_time_choices, things_for_both
from tests.factories import make_card, make_source, make_topic, timeline_entry
from tests.progress_page import ask_for_update, visible_text
from tests.quiz_page import start_quiz
from tests.timeline_setup import add_notes, switch_ai_chosen_questions_off

BETWEEN_TOPICS_COME_LATER = "Questions about two topics come when a second one has a timeline."


def names(things: list[TimelineEntry]) -> list[str]:
    return [each.name for each in things]


# --- Which things can be in a question about both ---------------------------------------------------


def test_a_thing_without_an_end_a_year_or_words_for_it_is_not_used():
    decade = timeline_entry("The printing boom", 1540, 1540, kind="event")
    decade.when_text = "the 1540s"
    entries = [
        timeline_entry("Alfred", 871, 899),
        timeline_entry("Cnut", 1016),
        timeline_entry("Offa", None),
        timeline_entry("The hall is built", 800, kind="event"),
        decade,
    ]

    assert names(things_for_both(entries, [])) == ["The hall is built", "Alfred"]


@pytest.mark.parametrize(
    "name, other_name",
    [("Cyrus", "Cyrus"), ("Cyrus", "Cyrus the Great"), ("Cyrus the Great", "cyrus")],
)
def test_a_name_that_is_in_both_topics_whole_or_in_part_is_not_used(name, other_name):
    entries = [timeline_entry(name, 559, 530), timeline_entry("Alfred", 871, 899)]
    # Also when the other topic has no years for it.
    others = [timeline_entry(other_name, None)]

    assert names(things_for_both(entries, others)) == ["Alfred"]


def test_a_name_that_is_only_part_of_a_word_is_another_name():
    assert names(things_for_both([timeline_entry("Ann", 1, 2)], [timeline_entry("Anne", 1, 2)])) == ["Ann"]


def test_a_name_that_says_its_own_time_is_not_used():
    crisis = timeline_entry("The crisis of the 14th century", 1301, 1400, kind="period", precision="century")
    crisis.when_text = "in the 14th century"

    assert names(things_for_both([crisis, timeline_entry("Alfred", 871, 899)], [])) == ["Alfred"]


@pytest.mark.parametrize(
    "name, start, end, used",
    [
        ("Crisis of the Third Century", 235, 284, False),
        ("The 3rd century crisis", 235, 284, False),
        ("The reforms of the twelfth century", 1090, 1110, False),
        ("The fourth century BC revival", -390, -350, False),
        ("Invasions of the fourth and fifth centuries", 376, 476, False),
        ("The Crusades of the 12th and 13th centuries", 1147, 1291, False),
        ("The depression of the 1930s", 1929, 1939, False),
        ("The famine of the 1840s", 1845, 1852, False),
        ("The Hundred Years' War", 1337, 1453, True),
        ("The Twelfth Century Society", 1800, 1850, True),
        ("Henry the Third", 235, 284, True),
    ],
)
def test_a_name_that_says_a_century_or_a_decade_is_not_used(name, start, end, used):
    assert bool(things_for_both([timeline_entry(name, start, end, kind="period")], [])) == used


def test_an_event_that_names_a_person_of_the_other_topic_goes_and_the_person_stays():
    greece = [
        timeline_entry("Alexander the Great", -356, -323, kind="lived"),
        timeline_entry("Pericles", -495, -429, kind="lived"),
        timeline_entry("Xerxes burns Athens", -480, kind="event"),
        timeline_entry("Darius sends a fleet to Marathon", -490, kind="event"),
        timeline_entry("Battle of Salamis", -479, kind="event"),
    ]
    persia = [
        timeline_entry("Xerxes I", -486, -465),
        timeline_entry("Darius I", -522, -487),
        timeline_entry("Darius III", -336, -330),
        timeline_entry("Alexander burns Persepolis", -331, kind="event"),
        timeline_entry("Cyrus takes Babylon", -539, kind="event"),
    ]

    assert sorted(names(things_for_both(greece, persia))) == [
        "Alexander the Great",
        "Battle of Salamis",
        "Pericles",
    ]
    assert sorted(names(things_for_both(persia, greece))) == [
        "Cyrus takes Babylon",
        "Darius I",
        "Darius III",
        "Xerxes I",
    ]


@pytest.mark.parametrize(
    "name, kind, other_name, other_kind, used",
    [
        ("Cyrus", "ruled", "Cyrus the Great", "lived", False),
        ("The Persian Wars", "period", "Persian Wars", "event", False),
        ("Henry VIII", "ruled", "Henry II", "ruled", True),
        ("World War I", "event", "World War II", "event", True),
        # Too short a word to say who is meant.
        ("Ann", "lived", "Ann takes the throne", "event", True),
    ],
)
def test_two_people_or_two_other_things_need_the_whole_name(name, kind, other_name, other_kind, used):
    one, other = (
        timeline_entry(name, 100, 110, kind=kind),
        timeline_entry(other_name, 200, 210, kind=other_kind),
    )

    assert names(things_for_both([one], [other])) == ([name] if used else [])
    assert names(things_for_both([other], [one])) == ([other_name] if used else [])


# --- What came first? ------------------------------------------------------------------------------


ENGLAND = [
    timeline_entry("Alfred", 871, 899),
    timeline_entry("Henry VII", 1485, 1509),
    timeline_entry("Victoria", 1837, 1901),
]
FRANCE = [
    timeline_entry("Charlemagne", 768, 814),
    timeline_entry("Louis XIV", 1643, 1715),
    timeline_entry("Napoleon", 1804, 1814),
]


def test_two_of_each_in_order_of_time():
    four = closest_four(ENGLAND, FRANCE)

    assert names(four) == ["Henry VII", "Louis XIV", "Napoleon", "Victoria"]


@pytest.mark.parametrize("gap, found", [(10, True), (9, False)])
def test_each_must_be_over_10_years_before_the_next_begins(gap, found):
    first = [timeline_entry("A", 100, 110), timeline_entry("B", 200, 210)]
    second = [timeline_entry("C", 110 + gap, 150), timeline_entry("D", 210 + gap, 250)]

    assert bool(closest_four(first, second)) == found
    assert bool(closest_four(second, first)) == found


@pytest.mark.parametrize("gap, found", [(60, True), (59, False)])
def test_about_counts_as_50_years_wider(gap, found):
    first = [timeline_entry("A", 100, 110, precision="about"), timeline_entry("B", 400, 410)]
    second = [timeline_entry("C", 110 + gap, 200), timeline_entry("D", 500, 510)]

    assert bool(closest_four(first, second)) == found


def test_a_century_counts_whole():
    # The 9th century: from 801 to 900.
    century = timeline_entry("A", 801, 900, precision="century")
    second = [timeline_entry("C", 1000, 1010), timeline_entry("D", 1100, 1110)]

    assert closest_four([century, timeline_entry("B", 905, 906)], second) == []
    assert closest_four([century, timeline_entry("B", 910, 911)], second)


def test_three_of_one_topic_and_one_of_the_other_are_not_enough():
    assert closest_four(ENGLAND, FRANCE[:1]) == []


def test_of_the_fours_the_one_closest_together_is_taken():
    first = [timeline_entry("A", 0, 1), timeline_entry("B", 1000, 1001), timeline_entry("C", 1100, 1101)]
    second = [timeline_entry("D", 500, 501), timeline_entry("E", 1050, 1051), timeline_entry("F", 1150, 1151)]

    assert names(closest_four(first, second)) == ["B", "E", "C", "F"]


def test_two_things_with_the_same_words_for_their_time_are_not_in_one_question():
    first = [timeline_entry("A", -500, -401), timeline_entry("B", 401, 500)]
    for each in first:
        each.when_text = "the 5th century"
    second = [timeline_entry("C", 600, 610), timeline_entry("D", 700, 710)]

    assert closest_four(first, second) == []


@pytest.mark.parametrize("other_name", ["Churchill", "churchill", "The Churchill"])
def test_a_name_is_in_a_question_once_however_it_is_written(other_name):
    first = [timeline_entry("Churchill", 1900, 1920, kind="worked"), timeline_entry(other_name, 1940, 1945)]
    second = [timeline_entry("C", 1000, 1010), timeline_entry("D", 1100, 1110)]

    assert closest_four(first, second) == []


def test_two_times_that_differ_only_in_capitals_are_not_in_one_question():
    first = [timeline_entry("A", -500, -401), timeline_entry("B", 401, 500)]
    first[0].when_text, first[1].when_text = "The 5th century", "the 5th century"
    second = [timeline_entry("C", 600, 610), timeline_entry("D", 700, 710)]

    assert closest_four(first, second) == []


def test_a_year_of_the_notes_does_not_leave_for_one_from_the_internet():
    first = [timeline_entry("A", 1000, 1001), timeline_entry("B", 1100, 1101)]
    second = [
        timeline_entry("C", 1050, 1051, web=True),
        timeline_entry("D", 1200, 1201),
        timeline_entry("E", 1300, 1301),
    ]

    # With C the four would be closer together.
    assert names(closest_four(first, second)) == ["A", "B", "D", "E"]
    assert "C" in names(closest_four(first, second[:2]))


# --- Around the same time --------------------------------------------------------------------------


HENRY_VIII = timeline_entry("Henry VIII", 1509, 1547)
FRANCIS = timeline_entry("Francis I", 1515, 1547)
LONG_BEFORE_OR_AFTER = [
    timeline_entry("Clovis", 481, 511),
    timeline_entry("Charlemagne", 768, 814),
    timeline_entry("Louis XIV", 1643, 1715),
]


def choices(asked: TimelineEntry, others: list[TimelineEntry]) -> list[str]:
    return names(same_time_choices(asked, others, others))


def test_the_right_one_and_three_that_were_long_before_or_after():
    others = [*LONG_BEFORE_OR_AFTER, FRANCIS]

    assert choices(HENRY_VIII, others) == ["Francis I", "Louis XIV", "Charlemagne", "Clovis"]


def test_of_many_wrong_ones_the_closest_in_time_are_taken():
    others = [FRANCIS, *LONG_BEFORE_OR_AFTER, timeline_entry("Louis XI", 1423, 1450)]

    assert choices(HENRY_VIII, others) == ["Francis I", "Louis XI", "Louis XIV", "Charlemagne"]


@pytest.mark.parametrize(
    "start, end, precision, found",
    [
        (1547, 1560, "year", True),
        (1557, 1560, "year", True),
        (1558, 1560, "year", False),
        (1480, 1499, "year", True),
        (1480, 1498, "year", False),
        (1515, 1547, "about", True),
        (1501, 1600, "century", False),
    ],
    ids=[
        "starts as he ends",
        "10 years after",
        "11 years after",
        "10 years before",
        "11 years before",
        "about",
        "a century",
    ],
)
def test_from_1500_on_the_right_one_shares_years_or_is_at_most_10_away(start, end, precision, found):
    right = timeline_entry("Francis I", start, end, precision=precision)

    assert bool(choices(HENRY_VIII, [right, *LONG_BEFORE_OR_AFTER])) == found


@pytest.mark.parametrize("precision, found", [("about", True), ("century", False)])
def test_what_is_asked_about_may_be_about_but_not_a_century(precision, found):
    asked = timeline_entry("Henry VIII", 1509, 1547, precision=precision)
    # Further away than the others, as an "about" is taken 50 years wider.
    others = [FRANCIS, *LONG_BEFORE_OR_AFTER[:2], timeline_entry("Louis XVI", 1774, 1792)]

    assert bool(choices(asked, others)) == found


def long_before(start: int) -> list[TimelineEntry]:
    """Three that were far from `start`."""
    return [timeline_entry(f"Wrong {years}", start - years, start - years + 10) for years in (600, 800, 1000)]


@pytest.mark.parametrize("start, years", [(1500, 10), (1000, 20), (-500, 50), (-1800, 76)])
def test_the_further_back_the_further_the_right_one_may_be(start, years):
    asked = timeline_entry("A", start, start + 20)
    wrong = long_before(start)

    for away, found in [(years, True), (years + 1, False)]:
        right = timeline_entry("B", asked.end_year + away, asked.end_year + away + 10)
        assert bool(choices(asked, [right, *wrong])) == found


@pytest.mark.parametrize("start, found", [(-520, True), (1880, False)])
def test_40_years_apart_is_around_the_same_time_in_500_bc_but_not_in_1900(start, found):
    asked = timeline_entry("A", start, start + 20)
    right = timeline_entry("B", start + 60, start + 70)

    assert bool(choices(asked, [right, *long_before(start)])) == found


@pytest.mark.parametrize("away, found", [(90, True), (89, False)])
def test_a_wrong_one_is_50_years_further_away_than_the_right_one(away, found):
    asked = timeline_entry("A", -520, -500)
    right = timeline_entry("B", -460, -450)  # 40 years away.
    wrong = [
        timeline_entry("C", -500 + away, -500 + away + 5),
        timeline_entry("D", 100, 110),
        timeline_entry("E", 300, 310),
    ]

    assert bool(choices(asked, [right, *wrong])) == found


@pytest.mark.parametrize(
    "start, away, found",
    [
        # 54 years are still around the time of 700 BC.
        (-700, 52, False),
        (-700, 60, True),
        # 200 years around 8000 BC, and 100 of doubt on top.
        (-8000, 180, False),
        (-8000, 300, False),
        (-8000, 301, True),
    ],
)
def test_a_wrong_one_is_never_around_the_same_time(start, away, found):
    asked = timeline_entry("A", start, start + 20)
    right = timeline_entry("B", start, start + 20)
    end = asked.end_year + away
    wrong = [timeline_entry("C", end, end + 5), *long_before(start)[:2]]

    assert bool(choices(asked, [right, *wrong])) == found


def test_an_empire_of_one_book_and_the_dynasties_of_another():
    def period(name: str, start: int, end: int) -> TimelineEntry:
        return timeline_entry(name, start, end, kind="period")

    assyria = period("Neo-Assyrian empire", -934, -609)
    china = [
        period("Shang", -1600, -1046),
        period("Western Zhou", -1046, -771),
        period("Eastern Zhou", -771, -256),
        period("Qin", -221, -206),
        period("Han", -202, 220),
    ]

    # Both Zhou share years with it. The closest is the right one, and the other one is no choice.
    assert choices(assyria, china) == ["Western Zhou", "Shang", "Qin", "Han"]


def test_pericles_and_the_persian_kings():
    pericles = timeline_entry("Pericles", -461, -429, kind="lived")
    reigns = [
        ("Cyrus the Great", -559, -530),
        ("Cambyses II", -530, -522),
        ("Darius I", -522, -486),
        ("Xerxes I", -486, -465),
        ("Artaxerxes I", -465, -424),
        ("Darius II", -423, -404),
        ("Artaxerxes II", -404, -358),
        ("Artaxerxes III", -358, -338),
        ("Darius III", -336, -330),
    ]

    found = choices(pericles, [timeline_entry(*reign) for reign in reigns])

    assert found == ["Artaxerxes I", "Cambyses II", "Cyrus the Great", "Artaxerxes III"]


@pytest.mark.parametrize(
    "start, end, precision, found",
    [
        (1440, 1459, "year", True),
        (1440, 1460, "year", False),
        (1597, 1600, "year", True),
        (1596, 1600, "year", False),
        (1380, 1409, "about", True),
        (1380, 1410, "about", False),
        (1301, 1400, "century", True),
    ],
    ids=[
        "50 years before",
        "49 years before",
        "50 years after",
        "49 years after",
        "about, 100 before",
        "about, 99 before",
        "a century",
    ],
)
def test_a_wrong_one_is_at_least_50_years_away_and_more_when_in_doubt(start, end, precision, found):
    wrong = timeline_entry("Louis", start, end, precision=precision)
    others = [FRANCIS, *LONG_BEFORE_OR_AFTER[:2], wrong]

    assert bool(choices(HENRY_VIII, others)) == found


def test_what_is_between_10_and_50_years_away_is_never_a_choice():
    between = timeline_entry("Louis XII", 1470, 1480)

    assert "Louis XII" not in choices(HENRY_VIII, [between, FRANCIS, *LONG_BEFORE_OR_AFTER])
    assert choices(HENRY_VIII, [between, *LONG_BEFORE_OR_AFTER]) == []


@pytest.mark.parametrize("start, found", [(-1574, True), (-1575, False)])
def test_before_1000_bc_both_may_be_dated_differently(start, found):
    asked = timeline_entry("Hammurabi", -1792, -1750)
    right = timeline_entry("A", -1760, -1700)
    # Further than the 75 years that are still around, and 50 more on each side for the doubt.
    wrong = [
        timeline_entry("B", start, start + 10),
        timeline_entry("C", -2500, -2450),
        timeline_entry("D", -600, -550),
    ]

    assert bool(choices(asked, [right, *wrong])) == found


def test_all_four_are_of_one_kind():
    others = [FRANCIS, *LONG_BEFORE_OR_AFTER[:2], timeline_entry("Louis XIV", 1643, 1715, kind="lived")]

    assert choices(HENRY_VIII, others) == []


def test_two_events_can_go_together():
    war = timeline_entry("A war", 1500, 1550, kind="event")
    others = [timeline_entry("A battle", 1520, kind="event")]
    others += [
        timeline_entry(f"War {number}", number * 100, number * 100 + 1, kind="event") for number in (5, 7, 9)
    ]

    assert choices(war, others)[0] == "A battle"


def test_the_right_one_is_the_closest_and_years_of_the_notes_go_first():
    searched = timeline_entry("Charles V", 1509, 1547, web=True)
    after = timeline_entry("Henry II", 1552, 1559)

    assert choices(HENRY_VIII, [after, FRANCIS, *LONG_BEFORE_OR_AFTER])[0] == "Francis I"
    assert choices(HENRY_VIII, [searched, after, *LONG_BEFORE_OR_AFTER])[0] == "Henry II"
    assert choices(HENRY_VIII, [searched, *LONG_BEFORE_OR_AFTER])[0] == "Charles V"


def test_of_those_that_share_years_the_one_that_shares_most_is_the_closest():
    short = timeline_entry("Edward VI", 1525, 1535)
    long = timeline_entry("Henry II", 1527, 1600)

    assert choices(HENRY_VIII, [short, long, *LONG_BEFORE_OR_AFTER])[0] == "Henry II"


def test_only_one_that_may_still_be_asked_is_the_right_one():
    others = [FRANCIS, *LONG_BEFORE_OR_AFTER]

    assert same_time_choices(HENRY_VIII, LONG_BEFORE_OR_AFTER, others) == []


def test_the_reading_is_told_to_say_when_something_that_lasted_began():
    assert '"The Hundred Years\' War begins"' in TIMELINE_SYSTEM_PROMPT
    assert TIMELINE_SYSTEM_PROMPT.count("For an event that lasted") == 1


# --- The cards -------------------------------------------------------------------------------------


def add_topic(db, title: str, *entries: TimelineEntry) -> Topic:
    topic = make_topic(db, title=title, categories=["history"])
    add_notes(db, topic, *entries)
    return topic


def copies(entries: list[TimelineEntry]) -> list[TimelineEntry]:
    """The same things once more, as an entry can only be saved once."""
    return [
        timeline_entry(
            each.name,
            each.start_year,
            each.end_year,
            kind=each.kind,
            precision=each.precision,
            web=bool(each.web_url),
        )
        for each in entries
    ]


# Two kings each, far apart: one "What came first?" and no other question, as with two of a group there is
# none within a topic, and none of them ruled at the same time.
def english() -> list[TimelineEntry]:
    return [timeline_entry("Alfred", 871, 899), timeline_entry("Victoria", 1837, 1901)]


def french() -> list[TimelineEntry]:
    return [timeline_entry("Charlemagne", 768, 814), timeline_entry("Napoleon", 1804, 1814)]


# One king, and a ruler at his time with three long before or after: one "Around the same time".
def one_king() -> list[TimelineEntry]:
    return [timeline_entry("Henry VIII", 1509, 1547)]


def french_at_his_time_and_not() -> list[TimelineEntry]:
    return [*copies(LONG_BEFORE_OR_AFTER), *copies([FRANCIS])]


def cards(db, kind: str | None = None) -> list[Card]:
    db.expire_all()
    query = select(Card).order_by(Card.id)
    if kind:
        query = query.where(Card.kind == kind)
    return list(db.scalars(query))


def things_of(card: Card) -> list[str]:
    things = load_content(card).things
    if card.kind == Kind.SAME_TIME:
        # The one asked about and the right one.
        things = things[:2]
    return [each.name for each in things]


def test_what_came_first_holds_two_things_of_each_topic(db, session_factory):
    england = add_topic(db, "England", *english())
    france = add_topic(db, "France", *french())

    assert add_timeline_cards(session_factory, england.id) == 1

    (card,) = cards(db)
    assert card.kind == Kind.TIMELINE_ORDER
    assert card.question == "What came first?"
    assert card.answer == (
        "1 → Charlemagne (France), from 768 to 814\n"
        "2 → Alfred (England), from 871 to 899\n"
        "3 → Napoleon (France), from 1804 to 1814\n"
        "4 → Victoria (England), from 1837 to 1901"
    )
    assert card.source_quote.splitlines() == [
        "Charlemagne: from 768 to 814.",
        "Alfred: from 871 to 899.",
        "Napoleon: from 1804 to 1814.",
        "Victoria: from 1837 to 1901.",
    ]
    assert load_content(card).place_texts() == ["1", "2", "3", "4"]
    assert load_content(card).choice_texts()[0] == "Charlemagne (France)"
    assert (card.topic_id, card.source_id) == (england.id, england.notes[0].id)
    assert card.other_source_id == france.notes[0].id
    assert not card.ai_chosen


def test_around_the_same_time_has_four_choices_of_the_other_topic(db, session_factory):
    england = add_topic(db, "England", *one_king())
    france = add_topic(db, "France", *french_at_his_time_and_not())

    assert add_timeline_cards(session_factory, england.id) == 1

    (card,) = cards(db)
    assert card.kind == Kind.SAME_TIME
    assert card.question == "France: who ruled around the time of Henry VIII?"
    assert card.answer == "Francis I"
    assert card.choices == ["Charlemagne", "Clovis", "Francis I", "Louis XIV"]
    assert card.source_quote.splitlines()[:2] == [
        "Henry VIII: from 1509 to 1547.",
        "Francis I: from 1515 to 1547.",
    ]
    content = load_content(card)
    assert [each.topic_title for each in content.things[:2]] == ["England", "France"]
    assert content.dated_lines()[:2] == [
        "Henry VIII, from 1509 to 1547",
        "Francis I, from 1515 to 1547",
    ]
    assert len(content.dated_lines()) == 5
    assert (card.topic_id, card.source_id) == (england.id, england.notes[0].id)
    assert card.other_source_id == france.notes[0].id


def test_around_the_same_time_can_ask_about_a_thing_of_the_other_topic(db, session_factory):
    england = add_topic(db, "England", *one_king())
    france = add_topic(db, "France", *french_at_his_time_and_not())

    add_timeline_cards(session_factory, france.id)

    # The four French rulers make a question of their own too.
    (card,) = cards(db, Kind.SAME_TIME)
    assert card.question == "France: who ruled around the time of Henry VIII?"
    assert card.topic_id == france.id
    assert (card.source_id, card.other_source_id) == (france.notes[0].id, england.notes[0].id)


@pytest.mark.parametrize(
    "asked_kind, choice_kind, question",
    [
        ("lived", "ruled", "France: who ruled around the time of Henry VIII?"),
        ("worked", "lived", "France: who lived around the time of Henry VIII?"),
        ("ruled", "worked", "France: who worked around the time of Henry VIII?"),
        ("event", "ruled", "France: who ruled around the time of “Henry VIII”?"),
        ("period", "event", "France: what happened around the time of “Henry VIII”?"),
        ("ruled", "period", "France: which empire or age was there around the time of Henry VIII?"),
    ],
)
def test_the_question_names_the_topic_of_the_choices(db, session_factory, asked_kind, choice_kind, question):
    end = 1509 if asked_kind == "event" else 1547
    england = add_topic(db, "England", timeline_entry("Henry VIII", 1509, end, kind=asked_kind))
    years = [(1500, 1550), (100, 101), (200, 201), (300, 301)]
    others = [timeline_entry(f"Other {number}", *each, kind=choice_kind) for number, each in enumerate(years)]
    add_topic(db, "France", *others)

    add_timeline_cards(session_factory, england.id)

    assert [card.question for card in cards(db, Kind.SAME_TIME)] == [question]


def test_a_name_is_asked_once_in_a_tap_also_with_two_kinds(db, session_factory):
    lived = timeline_entry("Henry VIII", 1491, 1547, kind="lived")
    england = add_topic(db, "England", *one_king(), lived)
    add_topic(db, "France", *french_at_his_time_and_not())

    add_timeline_cards(session_factory, england.id)

    assert len(cards(db, Kind.SAME_TIME)) == 1


def test_with_around_the_same_time_off_a_tap_makes_none_and_none_are_missing(db, session_factory):
    england = add_topic(db, "England", *one_king())
    add_topic(db, "France", *french_at_his_time_and_not())
    chosen = [kind for kind in Kind if kind != Kind.SAME_TIME]
    save_preferences(db, "10", chosen, list(Kind), "violet", True)
    db.commit()

    assert new_timeline_cards(db, england) == []
    assert add_timeline_cards(session_factory, england.id) == 0


def test_a_tap_makes_at_most_two_of_each_sort(db, session_factory):
    def kings(prefix: str, offset: int) -> list[TimelineEntry]:
        return [
            timeline_entry(f"{prefix} {number}", 200 * number + offset, 200 * number + offset + 50)
            for number in range(8)
        ]

    england = add_topic(db, "England", *kings("Edward", 0))
    add_topic(db, "France", *kings("Louis", 20))

    add_timeline_cards(session_factory, england.id)

    between = [card for card in cards(db) if card.other_source_id]
    assert [card.kind for card in between].count(Kind.TIMELINE_ORDER) == 2
    assert [card.kind for card in between].count(Kind.SAME_TIME) == 2


def test_the_newest_topic_comes_first(db, session_factory):
    england = add_topic(db, "England", *english(), *one_king())
    add_topic(db, "Scotland", timeline_entry("Kenneth", 1100, 1124), timeline_entry("David", 1200, 1214))
    add_topic(db, "Spain", timeline_entry("Pedro", 1300, 1324), timeline_entry("Carlos", 1700, 1724))
    add_topic(db, "France", *french())

    add_timeline_cards(session_factory, england.id)

    others = [card.other_source.topic.title for card in cards(db) if card.other_source_id]
    assert others == ["France", "Spain"]


@pytest.mark.parametrize("remove", [False, True])
def test_nothing_is_asked_twice_also_from_the_other_side(db, session_factory, remove):
    england = add_topic(db, "England", *english(), *one_king())
    france = add_topic(db, "France", *french_at_his_time_and_not(), timeline_entry("Napoleon", 1804, 1814))
    assert add_timeline_cards(session_factory, england.id) >= 2
    if remove:
        for card in cards(db):
            remove_card(db, card)
        db.commit()

    for _ in range(3):
        add_timeline_cards(session_factory, france.id)
        add_timeline_cards(session_factory, england.id)

    for kind in [Kind.TIMELINE_ORDER, Kind.SAME_TIME]:
        asked = [name for card in cards(db, kind) if card.other_source_id for name in things_of(card)]
        assert len(asked) == len(set(asked))


def test_each_pair_of_topics_asks_a_thing_once(db, session_factory):
    england = add_topic(db, "England", *english())
    add_topic(db, "France", *french())
    add_topic(db, "Spain", timeline_entry("Pedro", 1300, 1324), timeline_entry("Carlos", 1700, 1724))

    assert add_timeline_cards(session_factory, england.id) == 2
    assert add_timeline_cards(session_factory, england.id) == 0


def test_questions_between_topics_do_not_count_for_those_within_one(db, session_factory):
    england = add_topic(db, "England", *english())
    add_topic(db, "France", *french())
    add_timeline_cards(session_factory, england.id)

    add_notes(db, england, timeline_entry("Cnut", 1016, 1035))

    add_timeline_cards(session_factory, england.id)
    within = [card for card in cards(db) if not card.other_source_id]
    assert [things_of(card) for card in within] == [["Alfred", "Cnut", "Victoria"]]


def test_two_topics_at_once_do_not_make_the_same_question(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path / 'at_once.db'}")
    init_db(engine)
    session_factory = make_session_factory(engine)
    with session_factory() as db:
        topic_ids = [
            add_topic(db, "England", *english()).id,
            add_topic(db, "France", *french()).id,
        ]
    new_cards = timeline_job.new_timeline_cards

    def slowly(db, topic):
        questions = new_cards(db, topic)
        # Long enough for the other run to look at the cards too, if nothing holds it back.
        time.sleep(0.2)
        return questions

    monkeypatch.setattr(timeline_job, "new_timeline_cards", slowly)
    runs = [threading.Thread(target=add_timeline_cards, args=(session_factory, each)) for each in topic_ids]
    for run in runs:
        run.start()
    for run in runs:
        run.join(timeout=5)

    with session_factory() as db:
        assert len(cards(db)) == 1
    engine.dispose()


def two_topics_with_both_questions(db, session_factory) -> tuple[Topic, Topic]:
    england = add_topic(db, "England", *english(), *one_king())
    france = add_topic(db, "France", *french_at_his_time_and_not(), timeline_entry("Napoleon", 1804, 1814))
    add_timeline_cards(session_factory, england.id)
    assert {card.kind for card in cards(db) if card.other_source_id} == {Kind.TIMELINE_ORDER, Kind.SAME_TIME}
    return england, france


@pytest.mark.parametrize("side", [0, 1])
def test_deleting_the_notes_of_either_topic_takes_the_card_along(db, session_factory, side):
    topics = two_topics_with_both_questions(db, session_factory)

    delete_note_source(db, topics[side].notes[0])
    db.commit()

    assert [card for card in cards(db) if card.other_source_id] == []


@pytest.mark.parametrize("side", [0, 1])
def test_regenerating_the_notes_of_either_topic_leaves_the_card(db, session_factory, side):
    topics = two_topics_with_both_questions(db, session_factory)
    before = [card.id for card in cards(db)]

    reset_source_for_regeneration(db, topics[side].notes[0])
    db.commit()

    assert [card.id for card in cards(db)] == before


@pytest.mark.parametrize("side", [0, 1])
def test_deleting_either_topic_takes_the_card_along(db, session_factory, side):
    topics = two_topics_with_both_questions(db, session_factory)

    delete_topic(db, topics[side])
    db.commit()

    assert [card for card in cards(db) if card.other_source_id] == []


def test_the_card_belongs_to_the_newest_notes_it_quotes_on_each_side(db, session_factory):
    england = add_topic(db, "England", *english()[:1])
    newer_english = add_notes(db, england, *english()[1:])
    france = add_topic(db, "France", *french()[:1])
    newer_french = add_notes(db, france, *french()[1:])

    add_timeline_cards(session_factory, england.id)

    (card,) = cards(db)
    assert (card.source_id, card.other_source_id) == (newer_english.id, newer_french.id)


def test_a_topic_that_is_unmarked_gives_no_new_questions_and_keeps_the_old(db, session_factory):
    england = add_topic(db, "England", *english())
    france = add_topic(db, "France", *french())
    france.categories = []
    db.commit()

    assert add_timeline_cards(session_factory, england.id) == 0

    france.categories = ["history"]
    db.commit()
    add_timeline_cards(session_factory, england.id)
    france.categories = []
    db.commit()
    assert add_timeline_cards(session_factory, england.id) == 0
    assert len(cards(db)) == 1


def searched_french() -> list[TimelineEntry]:
    return [french()[0], timeline_entry("Napoleon", 1804, 1814, web=True)]


def test_a_year_from_the_internet_marks_the_card_and_keeps_its_link(db, session_factory):
    england = add_topic(db, "England", *english())
    add_topic(db, "France", *searched_french())

    add_timeline_cards(session_factory, england.id)

    (card,) = cards(db)
    content = load_content(card)
    assert card.ai_chosen
    assert list(content.web_sources()) == ["from 1804 to 1814"]
    assert [content.web_page_of_place(place) is not None for place in range(4)] == [False, False, True, False]


def test_with_ai_chosen_questions_off_only_years_of_the_notes_are_asked(db, session_factory):
    england = add_topic(db, "England", *english())
    add_topic(db, "France", *searched_french())
    switch_ai_chosen_questions_off(db)

    assert add_timeline_cards(session_factory, england.id) == 0


def test_editing_keeps_what_the_question_is(db, session_factory):
    england = add_topic(db, "England", *english())
    add_topic(db, "France", *french())
    add_timeline_cards(session_factory, england.id)
    (card,) = cards(db)

    edit = card_edit_from(card)
    edit.texts["Name 1"] = "Charles the Great"
    update_card(db, card, edit)
    db.commit()

    content = load_content(card)
    assert content.shows_years is False
    assert content.choice_texts()[0] == "Charles the Great (France)"
    assert card.answer.startswith("1 → Charles the Great (France), from 768 to 814\n")


def same_time_card(db, session_factory) -> Card:
    england = add_topic(db, "England", timeline_entry("Henry VIII", 1509, 1547, web=True))
    add_topic(db, "France", *french_at_his_time_and_not())
    add_timeline_cards(session_factory, england.id)
    (card,) = cards(db)
    return card


def test_an_edited_name_changes_the_choices_and_the_answer(db, session_factory):
    card = same_time_card(db, session_factory)

    edit = card_edit_from(card)
    edit.texts["Right choice"] = "Francis"
    update_card(db, card, edit)
    db.commit()

    assert card.choices == ["Charlemagne", "Clovis", "Francis", "Louis XIV"]
    assert card.answer == "Francis"
    assert card.ai_chosen


def test_an_edit_that_makes_two_choices_the_same_is_refused(db, session_factory):
    card = same_time_card(db, session_factory)

    edit = card_edit_from(card)
    edit.texts["Right choice"] = "Clovis"

    with pytest.raises(CardEditError, match="The choices must all be different."):
        update_card(db, card, edit)


def test_a_time_that_is_changed_by_hand_loses_its_link_and_the_mark(db, session_factory):
    card = same_time_card(db, session_factory)

    edit = card_edit_from(card)
    edit.texts["When, asked about"] = "from 1509 to 1546"
    update_card(db, card, edit)
    db.commit()

    assert load_content(card).web_sources() == {}
    assert not card.ai_chosen


# --- On the pages ----------------------------------------------------------------------------------


def test_what_came_first_shows_the_topics_but_no_years_until_it_is_answered(client, web_app, web_db):
    england = add_topic(web_db, "England", *english())
    add_topic(web_db, "France", *french())
    add_timeline_cards(web_app.state.session_factory, england.id)

    page = start_quiz(client)

    assert "England and France" in page.text
    assert "What came first?" in page.text
    assert "Charlemagne (France)" in page.labels
    assert "768" not in page.text
    # Each tap goes to the first empty place.
    for name in ["Charlemagne (France)", "Alfred (England)", "Napoleon (France)", "Victoria (England)"]:
        page = page.tap(name)
    page = page.tap("Check")

    assert "1 → Charlemagne (France), from 768 to 814" in page.text
    assert "Quotes from your notes on England and France" in page.text


def test_around_the_same_time_is_played_like_multiple_choice(client, web_app, web_db, saved_reviews):
    england = add_topic(web_db, "England", *one_king())
    add_topic(web_db, "France", *french_at_his_time_and_not())
    add_timeline_cards(web_app.state.session_factory, england.id)

    page = start_quiz(client)

    assert "France: who ruled around the time of Henry VIII?" in page.text
    assert "1515" not in page.text
    page = page.tap("Francis I")
    assert "Right!" in page.text
    assert "Francis I, from 1515 to 1547" in page.text
    assert "Henry VIII, from 1509 to 1547" in page.text
    assert "From your notes on England and France" in page.text
    assert [review.answer_text for review in saved_reviews()] == ["Francis I"]
    history = client.get("/history").text
    day = client.get("/history/" + history.split('href="/history/')[1].split('"')[0]).text
    assert "Francis I, from 1515 to 1547" in visible_text(day)
    assert "From your notes on England and France" in visible_text(day)


def test_the_card_is_listed_with_the_other_topic(client, web_app, web_db):
    england = add_topic(web_db, "England", *one_king())
    add_topic(web_db, "France", *french_at_his_time_and_not())
    add_timeline_cards(web_app.state.session_factory, england.id)

    page = visible_text(client.get(f"/topics/{england.id}").text)

    assert "Timeline questions (1)" in page
    assert "Around the same time · with France" in page
    found = client.get(f"/topics/{england.id}/cards/timeline", params={"search": "clovis"}).text
    assert "France: who ruled around the time of Henry VIII?" in found


def test_with_one_timeline_the_panel_says_when_questions_between_topics_come(client, web_db):
    england = add_topic(web_db, "England", *english())
    assert BETWEEN_TOPICS_COME_LATER in client.get(f"/topics/{england.id}").text

    france = add_topic(web_db, "France")
    assert BETWEEN_TOPICS_COME_LATER in client.get(f"/topics/{england.id}").text

    add_notes(web_db, france, *french())

    assert BETWEEN_TOPICS_COME_LATER not in client.get(f"/topics/{england.id}").text


def test_without_anything_on_the_list_the_panel_does_not_say_it(client, web_db):
    england = add_topic(web_db, "England")

    assert BETWEEN_TOPICS_COME_LATER not in client.get(f"/topics/{england.id}").text


def test_the_button_is_there_when_only_questions_between_topics_are_missing(
    client, web_app, web_db, fake_provider
):
    england = add_topic(web_db, "England", *english())
    add_topic(web_db, "France", *french())
    for notes in web_db.scalars(select(NoteSource)):
        notes.timeline_status = "read"
    web_db.commit()

    page = client.get(f"/topics/{england.id}").text
    assert "Your timeline has more questions to make." in page

    client.post(f"/topics/{england.id}/timeline")

    assert [card.question for card in cards(web_db)] == ["What came first?"]
    assert fake_provider.calls == []
    assert "Make timeline questions" not in client.get(f"/topics/{england.id}").text


def test_a_tap_that_leaves_questions_for_the_next_one_does_not_say_that_it_failed(client, web_db):
    def kings(prefix: str, offset: int) -> list[TimelineEntry]:
        return [timeline_entry(f"{prefix} {n}", 200 * n + offset, 200 * n + offset + 50) for n in range(8)]

    england = add_topic(web_db, "England", *kings("Edward", 0))
    add_topic(web_db, "France", *kings("Louis", 20))
    for notes in web_db.scalars(select(NoteSource)):
        notes.timeline_status = "read"
    web_db.commit()
    page = client.get(f"/topics/{england.id}").text

    tapped = client.post(f"/topics/{england.id}/timeline", headers={"HX-Request": "true"}).text
    update = visible_text(ask_for_update(client, page, tapped).text)

    assert "new questions, first in" in update
    assert "Your timeline has more questions to make." in update
    assert "could not be made" not in update


def test_the_demo_shows_both_sorts(db, session_factory):
    mock = MockProvider()
    notes = {
        "England": "Alfred (871 - 899)\nHenry VIII (1509 - 1547)\n",
        "France": "Clovis (481 - 511)\nCharlemagne (768 - 814)\n"
        "Francis I (1515 - 1547)\nLouis XIV (1643 - 1715)\n",
    }
    for title, text in notes.items():
        topic = make_topic(db, title=title, categories=["history"])
        make_source(db, topic, text=text).timeline_status = "reading"
    db.commit()

    for topic in list(db.scalars(select(Topic).order_by(Topic.id))):
        run_timeline(session_factory, lambda: mock, topic.id)

    assert {card.kind for card in cards(db) if card.other_source_id} == {Kind.SAME_TIME, Kind.TIMELINE_ORDER}


def test_a_compare_card_does_not_count_as_a_question_between_timelines(db, session_factory):
    england = add_topic(db, "England", *english())
    france = add_topic(db, "France", *french())
    make_card(
        db, england.notes[0], Kind.COMPARE_TOPICS, content={"other_quote": "q"}, other_source=france.notes[0]
    )
    db.commit()

    assert add_timeline_cards(session_factory, england.id) == 1
