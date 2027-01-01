"""The questions that are made from the timeline of a topic, without a model: which ones, that nothing is
asked twice, and which notes a card belongs to.
"""

import threading
import time

import pytest
from sqlalchemy import select

from quiz.cards.editing import card_edit_from, update_card
from quiz.db import init_db, make_engine, make_session_factory
from quiz.generation import job
from quiz.generation.job import add_timeline_cards
from quiz.library import (
    delete_note_source,
    delete_topic,
    mark_ai_questions_started,
    remove_card,
    reset_source_for_regeneration,
)
from quiz.models import Card, NoteSource, TimelineEntry, Topic
from quiz.preferences import save_preferences
from quiz.question_types.base import WebPage
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import load_content
from tests.factories import make_card, make_source, make_topic


def thing(
    name: str, start: int, end: int | None = None, kind: str = "ruled", group: str = "Kings of England"
) -> TimelineEntry:
    """A thing of the timeline, of notes that say "<name>: from <start> to <end>."."""
    end = start if end is None else end
    when = f"from {start} to {end}"
    return TimelineEntry(
        kind=kind,
        group_name=group if kind in ("ruled", "lived", "worked") else "",
        name=name,
        when_text=when,
        start_year=start,
        end_year=end,
        quote=f"{name}: {when}.",
    )


HENRY_VII = ("Henry VII", 1485, 1509)
HENRY_VIII = ("Henry VIII", 1509, 1547)
EDWARD_VI = ("Edward VI", 1547, 1553)
TUDORS = [HENRY_VII, HENRY_VIII, EDWARD_VI]


def kings(count: int) -> list[TimelineEntry]:
    return [thing(f"King number {number}", 10 * number, 10 * number + 10) for number in range(1, count + 1)]


def add_topic(db, *entries: TimelineEntry) -> Topic:
    topic = make_topic(db, title="England")
    topic.categories = ["history"]
    add_notes(db, topic, *entries)
    return topic


def add_notes(db, topic: Topic, *entries: TimelineEntry) -> NoteSource:
    source = make_source(db, topic)
    source.timeline_entries = list(entries)
    db.commit()
    db.refresh(topic)
    return source


def cards(db) -> list[Card]:
    db.expire_all()
    return list(db.scalars(select(Card).order_by(Card.id)))


def names_of(card: Card) -> list[str]:
    return [each["name"] for each in card.content["things"]]


def make_questions(session_factory, topic: Topic) -> int:
    return add_timeline_cards(session_factory, topic.id)


def test_what_a_question_holds(db, session_factory):
    topic = add_topic(db, *[thing(*each) for each in TUDORS])

    assert make_questions(session_factory, topic) == 1

    (card,) = cards(db)
    assert card.kind == Kind.TIMELINE_ORDER
    assert card.question == "Kings of England: who ruled when?"
    assert card.answer == (
        "from 1485 to 1509 → Henry VII\nfrom 1509 to 1547 → Henry VIII\nfrom 1547 to 1553 → Edward VI"
    )
    assert card.source_quote.splitlines() == [
        "Henry VII: from 1485 to 1509.",
        "Henry VIII: from 1509 to 1547.",
        "Edward VI: from 1547 to 1553.",
    ]
    assert card.content["things"][0] == {
        "name": "Henry VII",
        "when": "from 1485 to 1509",
        "quote": "Henry VII: from 1485 to 1509.",
        "web_url": "",
        "web_title": "",
        "topic_title": "",
    }
    assert card.source_id == topic.notes[0].id
    assert (card.ai_chosen, card.review_count, card.is_active) == (False, 0, True)


@pytest.mark.parametrize(
    "kind, group, question",
    [
        ("ruled", "Tudors", "Tudors: who ruled when?"),
        ("lived", "Tudors", "Tudors: who lived when?"),
        ("worked", "Tudors", "Tudors: who worked when?"),
        ("ruled", "", "England: who ruled when?"),
        ("event", "", "England: what happened when?"),
        ("period", "", "England: which was when?"),
    ],
)
def test_the_question_asks_in_words_that_fit_the_kind(db, session_factory, kind, group, question):
    topic = add_topic(db, *[thing(*each, kind=kind, group=group) for each in TUDORS])

    make_questions(session_factory, topic)

    assert [card.question for card in cards(db)] == [question]


def test_two_things_are_not_enough(db, session_factory):
    topic = add_topic(db, thing(*HENRY_VII), thing(*HENRY_VIII))

    assert make_questions(session_factory, topic) == 0
    assert cards(db) == []


def test_a_thing_in_several_notes_is_in_one_question_once(db, session_factory):
    topic = add_topic(db, thing(*HENRY_VII), thing(*HENRY_VIII))
    add_notes(db, topic, thing(*HENRY_VII), thing(*EDWARD_VI))

    make_questions(session_factory, topic)

    assert [names_of(card) for card in cards(db)] == [["Henry VII", "Henry VIII", "Edward VI"]]


@pytest.mark.parametrize("remove", [False, True])
def test_a_second_run_adds_nothing(db, session_factory, remove):
    topic = add_topic(db, *kings(9))
    assert make_questions(session_factory, topic) == 3
    if remove:
        for card in cards(db):
            remove_card(db, card)
        db.commit()

    assert make_questions(session_factory, topic) == 0
    assert len(cards(db)) == 3


def test_a_new_king_adds_only_a_group_with_him(db, session_factory):
    topic = add_topic(db, *kings(9))
    make_questions(session_factory, topic)
    old = [(card.id, card.content) for card in cards(db)]

    add_notes(db, topic, thing("King number 10", 100, 110))

    assert make_questions(session_factory, topic) == 1
    after = cards(db)
    assert [(card.id, card.content) for card in after[:-1]] == old
    assert "King number 10" in names_of(after[-1])


def test_the_same_people_are_not_asked_again_for_another_kind_of_time(db, session_factory):
    reigns = [thing(*each) for each in TUDORS]
    lives = [thing(name, start - 30, end, kind="lived") for name, start, end in TUDORS]
    topic = add_topic(db, *reigns, *lives)

    assert make_questions(session_factory, topic) == 1


@pytest.mark.parametrize("label, text", [("Name 1", "King Henry VII"), ("When 1", "1485 to 1509")])
def test_an_edited_question_is_not_made_again(db, session_factory, label, text):
    topic = add_topic(db, *[thing(*each) for each in TUDORS])
    make_questions(session_factory, topic)
    (card,) = cards(db)
    edit = card_edit_from(card)
    edit.texts[label] = text
    update_card(db, card, edit)
    db.commit()

    assert make_questions(session_factory, topic) == 0


def test_another_time_in_the_same_sentence_is_still_asked(db, session_factory):
    things = [thing(*each) for each in TUDORS]
    mary = thing("Mary I", 1553, 1558)
    for each in [*things, mary]:
        each.quote = "One sentence about all of them."
    topic = add_topic(db, *things)
    make_questions(session_factory, topic)

    add_notes(db, topic, mary)

    assert make_questions(session_factory, topic) == 1


def events() -> list[TimelineEntry]:
    return [
        thing("The army is reformed", 745, kind="event"),
        thing("Samaria falls", 722, 722, kind="event"),
        thing("Nineveh is destroyed", 800, kind="event"),
    ]


def order_card(db, topic: Topic, quotes: list[str]) -> Card:
    content = {"events": [{"text": f"Event {number}", "quote": quote} for number, quote in enumerate(quotes)]}
    return make_card(db, topic.notes[0], Kind.ORDER_EVENTS, content=content)


def test_an_order_card_with_the_same_sentences_stops_the_question(db, session_factory):
    topic = add_topic(db, *events())
    # One quote is a part of the thing's, and another holds it.
    quotes = [
        "The army is reformed: from 745 to 745",
        "Samaria falls: from 722 to 722.",
        "And then. Nineveh is destroyed: from 800 to 800.",
    ]
    order_card(db, topic, quotes)
    db.commit()

    assert make_questions(session_factory, topic) == 0


def test_an_order_card_with_only_some_of_them_does_not(db, session_factory):
    topic = add_topic(db, *events())
    order_card(db, topic, ["The army is reformed: from 745 to 745.", "Samaria falls", "Another sentence."])
    db.commit()

    assert make_questions(session_factory, topic) == 1


def match_card(db, topic: Topic, matches: list[str]) -> Card:
    answer = "\n".join(f"{name} → {match}" for (name, _, _), match in zip(TUDORS, matches, strict=True))
    pairs = [
        {"left": name, "right": match, "quote": "q"}
        for (name, _, _), match in zip(TUDORS, matches, strict=True)
    ]
    return make_card(db, topic.notes[0], Kind.MATCH_PAIRS, answer=answer, content={"pairs": pairs})


def test_a_match_with_the_names_and_their_times_stops_the_question(db, session_factory):
    topic = add_topic(db, *[thing(*each) for each in TUDORS])
    match_card(db, topic, [f"ruled from {start} to {end}" for _, start, end in TUDORS])
    db.commit()

    assert make_questions(session_factory, topic) == 0


@pytest.mark.parametrize(
    "matches",
    [
        ["Richmond Palace", "Nonsuch Palace", "Christ's Hospital"],
        # The time of another one.
        ["ruled from 1509 to 1547", "ruled from 1547 to 1553", "ruled from 1485 to 1509"],
    ],
    ids=["what they built", "the wrong times"],
)
def test_a_match_that_does_not_ask_their_time_does_not(db, session_factory, matches):
    topic = add_topic(db, *[thing(*each) for each in TUDORS])
    match_card(db, topic, matches)
    db.commit()

    assert make_questions(session_factory, topic) == 1


def test_cards_of_another_topic_ask_nothing_of_this_one(db, session_factory):
    first = add_topic(db, *[thing(*each) for each in TUDORS])
    second = add_topic(db, *[thing(*each) for each in TUDORS])

    assert make_questions(session_factory, first) == 1
    assert make_questions(session_factory, second) == 1


def topic_with_a_card_of_two_notes(db, session_factory) -> tuple[NoteSource, NoteSource]:
    topic = add_topic(db, thing(*HENRY_VII), thing(*HENRY_VIII))
    newer = add_notes(db, topic, thing(*EDWARD_VI))
    make_questions(session_factory, topic)
    older = topic.notes[0]
    return older, newer


def test_a_card_belongs_to_the_newest_notes_it_quotes(db, session_factory):
    _, newer = topic_with_a_card_of_two_notes(db, session_factory)

    assert [card.source_id for card in cards(db)] == [newer.id]


def test_deleting_the_newest_notes_takes_the_card_along(db, session_factory):
    _, newer = topic_with_a_card_of_two_notes(db, session_factory)

    delete_note_source(db, newer)
    db.commit()

    assert cards(db) == []


def test_deleting_only_older_notes_leaves_the_card(db, session_factory):
    older, _ = topic_with_a_card_of_two_notes(db, session_factory)

    delete_note_source(db, older)
    db.commit()

    assert len(cards(db)) == 1


def test_regenerating_leaves_the_timeline_questions_with_their_progress(db, session_factory):
    topic = add_topic(db, *[thing(*each) for each in TUDORS])
    make_questions(session_factory, topic)
    notes = topic.notes[0]
    make_card(db, notes)
    (question, _) = cards(db)
    question.review_count = 3
    due = question.due
    db.commit()

    reset_source_for_regeneration(db, db.get(NoteSource, notes.id))
    db.commit()

    (kept,) = cards(db)
    assert (kept.id, kept.kind, kept.review_count, kept.due) == (question.id, Kind.TIMELINE_ORDER, 3, due)


def test_a_topic_without_a_timeline_gets_none(db, session_factory):
    topic = add_topic(db, *[thing(*each) for each in TUDORS])
    topic.categories = []
    db.commit()

    assert make_questions(session_factory, topic) == 0
    assert cards(db) == []


def test_a_deleted_topic_gets_none(db, session_factory):
    topic = add_topic(db, *[thing(*each) for each in TUDORS])
    topic_id = topic.id
    delete_topic(db, topic)
    db.commit()

    assert add_timeline_cards(session_factory, topic_id) == 0


def test_after_new_questions_ai_chosen_ones_can_be_asked_again(db, session_factory):
    topic = add_topic(db, *[thing(*each) for each in TUDORS])
    search = mark_ai_questions_started(db, topic)
    search.status, search.nothing_left = "done", True
    db.commit()

    make_questions(session_factory, topic)

    db.expire_all()
    assert not db.get(NoteSource, search.id).nothing_left


def test_two_runs_at_once_do_not_make_the_same_question(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path / 'at_once.db'}")
    init_db(engine)
    session_factory = make_session_factory(engine)
    with session_factory() as db:
        topic_id = add_topic(db, *[thing(*each) for each in TUDORS]).id
    new_cards = job.new_timeline_cards

    def slowly(db, topic):
        questions = new_cards(db, topic)
        # Long enough for the other run to look at the cards too, if nothing holds it back.
        time.sleep(0.2)
        return questions

    monkeypatch.setattr(job, "new_timeline_cards", slowly)
    runs = [threading.Thread(target=add_timeline_cards, args=(session_factory, topic_id)) for _ in range(2)]
    for run in runs:
        run.start()
    for run in runs:
        run.join(timeout=5)

    with session_factory() as db:
        assert len(cards(db)) == 1
    engine.dispose()


# --- Years from the internet -----------------------------------------------------------------------

PAGE = "https://example.com/kings"


def searched(name: str, start: int, end: int) -> TimelineEntry:
    """A thing whose years are from the internet: its quote has the name alone."""
    entry = thing(name, start, end)
    entry.quote, entry.web_url, entry.web_title = f"{name} was a king.", PAGE, "List of kings"
    return entry


def test_a_year_from_the_internet_marks_the_question_and_keeps_its_link(db, session_factory):
    topic = add_topic(db, thing(*HENRY_VII), searched(*HENRY_VIII), thing(*EDWARD_VI))

    make_questions(session_factory, topic)

    (card,) = cards(db)
    assert card.ai_chosen
    assert [(each["web_url"], each["web_title"]) for each in card.content["things"]] == [
        ("", ""),
        (PAGE, "List of kings"),
        ("", ""),
    ]
    assert load_content(card).web_sources() == {"from 1509 to 1547": WebPage(PAGE, "List of kings")}


def searched_question(db, session_factory) -> Card:
    """One question of which all three times are from the internet."""
    make_questions(session_factory, add_topic(db, *[searched(*each) for each in TUDORS]))
    (card,) = cards(db)
    return card


def edit_texts(db, card: Card, texts: dict[str, str]) -> Card:
    edit = card_edit_from(card)
    edit.texts |= texts
    update_card(db, card, edit)
    db.commit()
    return cards(db)[0]


def links_of(card: Card) -> list[tuple[str, str]]:
    return [(each["web_url"], each["web_title"]) for each in card.content["things"]]


def test_a_changed_name_keeps_the_links(db, session_factory):
    card = searched_question(db, session_factory)

    # Only the spaces of the first time differ.
    card = edit_texts(db, card, {"Name 2": "Harry VIII", "When 1": " from 1485  to 1509 "})

    assert card.ai_chosen
    assert [url for url, _ in links_of(card)] == [PAGE] * 3


def test_a_time_that_is_changed_by_hand_loses_its_link(db, session_factory):
    card = searched_question(db, session_factory)

    card = edit_texts(db, card, {"When 2": "from 1509 to 1546"})

    assert card.ai_chosen
    assert links_of(card) == [(PAGE, "List of kings"), ("", ""), (PAGE, "List of kings")]


def test_a_question_without_a_link_left_is_no_longer_ai_chosen(db, session_factory):
    card = searched_question(db, session_factory)

    card = edit_texts(db, card, {"When 1": "1485", "When 2": "1509", "When 3": "1547"})

    assert not card.ai_chosen
    assert links_of(card) == [("", "")] * 3


def test_an_order_card_with_the_sentences_of_searched_things_does_not_stop_the_question(db, session_factory):
    # Those sentences have no time, so the card does not ask it.
    topic = add_topic(db, *[searched(*each) for each in TUDORS])
    order_card(db, topic, [f"{name} was a king." for name, _, _ in TUDORS])

    assert make_questions(session_factory, topic) == 1


def switch_ai_chosen_questions_off(db) -> None:
    save_preferences(db, "10", list(Kind), list(Kind), "violet", False)
    db.commit()


def test_with_ai_chosen_questions_off_only_years_of_the_notes_are_asked(db, session_factory):
    noted = [thing(*HENRY_VII), thing(*HENRY_VIII), thing(*EDWARD_VI)]
    topic = add_topic(db, *noted, searched("Mary I", 1553, 1558))
    switch_ai_chosen_questions_off(db)

    make_questions(session_factory, topic)

    (card,) = cards(db)
    assert names_of(card) == ["Henry VII", "Henry VIII", "Edward VI"]
    assert not card.ai_chosen


def test_with_ai_chosen_questions_off_an_ai_chosen_card_asks_nothing(db, session_factory):
    noted = [thing(*HENRY_VII), thing(*HENRY_VIII), thing(*EDWARD_VI)]
    topic = add_topic(db, *noted, searched("Mary I", 1553, 1558))
    make_questions(session_factory, topic)
    (with_searched,) = cards(db)
    assert with_searched.ai_chosen
    assert make_questions(session_factory, topic) == 0

    switch_ai_chosen_questions_off(db)

    # The card that asks them now is not asked, so another one is made from the notes alone.
    assert make_questions(session_factory, topic) == 1
    assert names_of(cards(db)[-1]) == ["Henry VII", "Henry VIII", "Edward VI"]
