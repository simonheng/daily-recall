"""The sections of cards on the page of a topic: "Cards from your notes", "AI-chosen cards", "Timeline
questions" and "Left out".
The list and the search of one section are in test_web_card_search.py.
"""

import re
from collections import Counter

import pytest

from quiz.models import Card, Topic
from quiz.question_types.kinds import Kind
from quiz.web.helpers import STATIC_DIR
from tests.factories import (
    CONTENT_EXAMPLES,
    make_ai_chosen_card,
    make_card,
    make_source,
    make_topic,
)
from tests.progress_page import ask_for_card_lists, visible_text

SECTIONS = ["notes", "ai-chosen"]
NOT_SHOWN = "data-is-hidden"
SEARCH_HINT = "The search also finds removed cards."


@pytest.fixture
def topic(web_db) -> Topic:
    topic = make_topic(web_db, title="Roman food")
    web_db.commit()
    return topic


def add_note_cards(web_db, topic: Topic, *questions: str) -> list[Card]:
    source = make_source(web_db, topic)
    cards = [make_card(web_db, source, question=question) for question in questions]
    web_db.commit()
    return cards


def add_ai_chosen_cards(web_db, topic: Topic, *questions: str) -> list[Card]:
    source = make_source(web_db, topic, ai_chosen=True)
    cards = [make_ai_chosen_card(web_db, source, question=question) for question in questions]
    web_db.commit()
    return cards


def topic_page(client, topic: Topic) -> str:
    return client.get(f"/topics/{topic.id}").text


def section_of(page: str, name: str) -> str:
    start = page.index(f'id="cards-{name}"')
    return page[start : page.index("</details>", start)]


def title_of(page_or_update: str, name: str) -> str:
    (title,) = re.findall(rf'<span id="cards-{name}-title"[^>]*>([^<]*)</span>', page_or_update)
    return title


def is_shown(page_or_update: str, name: str) -> bool:
    (tag,) = re.findall(rf'<span id="cards-{name}-title"[^>]*>', page_or_update)
    return NOT_SHOWN not in tag


def questions_in(part: str) -> list[str]:
    return re.findall(r'<p class="card-question">([^<]*)</p>', part)


def listed_questions(update: str) -> list[str]:
    """The questions of the list or the results, without the left-out cards that go elsewhere."""
    return questions_in(re.split(r'<div id="notes"|<span id="cards-', update)[0])


def places_of(update: str) -> set[str]:
    """The ids of the parts of an update that go to a place of their own."""
    tags = re.findall(r"<[^>]*hx-swap-oob[^>]*>", update)
    return {re.search(r'\bid="([^"]+)"', tag).group(1) for tag in tags}


# --- The page --------------------------------------------------------------------------------------


def test_the_sections_are_in_order_folded_and_look_alike(client, web_db, topic):
    add_note_cards(web_db, topic, "Bread?")
    add_ai_chosen_cards(web_db, topic, "Garum?")

    page = topic_page(client, topic)

    panels = re.findall(r'<details class="([^"]*)" id="(cards-[^"]*|left-out)"', page)
    assert panels == [
        ("panel folded card-section", "cards-notes"),
        ("panel folded card-section", "cards-ai-chosen"),
        ("panel folded", "left-out"),
    ]
    assert re.search(r"<details[^>]* open", page) is None


def test_every_card_is_in_one_of_the_two_sections(client, web_db, topic):
    add_note_cards(web_db, topic, "Bread?", "Wine?")
    add_ai_chosen_cards(web_db, topic, "Garum?")

    page = topic_page(client, topic)

    assert title_of(page, "notes") == "Cards from your notes (2)"
    assert title_of(page, "ai-chosen") == "AI-chosen cards (1)"
    assert questions_in(section_of(page, "notes")) == ["Bread?", "Wine?"]
    assert questions_in(section_of(page, "ai-chosen")) == ["Garum?"]


@pytest.mark.parametrize("search", ["", "new"])
def test_ai_chosen_cards_are_listed_newest_first_and_the_others_as_made(client, web_db, topic, search):
    add_note_cards(web_db, topic, "Old new bread?", "New new bread?")
    add_ai_chosen_cards(web_db, topic, "Old new garum?", "New new garum?")

    notes = ask_for_card_lists(client, topic.id, search, "notes")
    ai_chosen = ask_for_card_lists(client, topic.id, search, "ai-chosen")

    assert listed_questions(notes) == ["Old new bread?", "New new bread?"]
    assert listed_questions(ai_chosen) == ["New new garum?", "Old new garum?"]


def test_without_ai_chosen_cards_their_section_is_not_shown(client, topic):
    page = topic_page(client, topic)

    assert not is_shown(page, "ai-chosen")
    assert is_shown(page, "notes")
    assert title_of(page, "notes") == "Cards from your notes (0)"


def test_a_topic_with_only_ai_chosen_cards_has_both_sections(client, web_db, topic):
    add_ai_chosen_cards(web_db, topic, "Garum?")

    page = topic_page(client, topic)

    assert is_shown(page, "notes")
    assert is_shown(page, "ai-chosen")
    assert title_of(page, "notes") == "Cards from your notes (0)"


def test_when_all_ai_chosen_cards_are_removed_their_section_stays_to_find_them(client, web_db, topic):
    (card,) = add_ai_chosen_cards(web_db, topic, "Garum?")
    client.post(f"/cards/{card.id}/remove")

    page = topic_page(client, topic)
    update = ask_for_card_lists(client, topic.id, section="ai-chosen")
    found = ask_for_card_lists(client, topic.id, "garum", "ai-chosen")

    for shown in (page, update):
        assert is_shown(shown, "ai-chosen")
        assert title_of(shown, "ai-chosen") == "AI-chosen cards (0)"
    assert listed_questions(update) == []
    assert listed_questions(found) == ["Garum?"]
    assert "Removed. It does not come up in a quiz." in found
    assert ">Put back</button>" in found


def test_no_id_is_twice_and_each_label_has_its_own_field(client, web_db, topic):
    add_note_cards(web_db, topic, "Bread?")
    add_ai_chosen_cards(web_db, topic, "Garum?")

    page = topic_page(client, topic)

    ids = Counter(re.findall(r'\bid="([^"]+)"', page))
    assert [element_id for element_id, count in ids.items() if count > 1] == []
    for name in SECTIONS:
        section = section_of(page, name)
        assert f'<label class="label" for="search-{name}">Search cards</label>' in section
        assert f'<input id="search-{name}" type="search" name="search"' in section
        assert f'id="found-count-{name}"' in section
        assert f'hx-get="/topics/{topic.id}/cards/{name}"' in section
        assert f'hx-target="#card-list-{name}"' in section
        # Two search forms on one page need names, and the title of the section is one.
        assert f'aria-labelledby="cards-{name}-title"' in section
        assert 'hx-trigger="submit, input delay:300ms, cards-changed from:body"' in section


@pytest.mark.parametrize("state", ["suspended", "set_aside"])
def test_an_empty_list_says_that_the_search_finds_the_removed_cards(client, web_db, topic, state):
    (note_card,) = add_note_cards(web_db, topic, "Bread?")
    (ai_chosen_card,) = add_ai_chosen_cards(web_db, topic, "Garum?")
    setattr(note_card, state, True)
    setattr(ai_chosen_card, state, True)
    web_db.commit()

    page = topic_page(client, topic)

    for name in SECTIONS:
        for shown in (section_of(page, name), ask_for_card_lists(client, topic.id, section=name)):
            assert f"No cards for the quiz. {SEARCH_HINT}" in visible_text(shown)


def test_a_section_that_never_had_cards_does_not_speak_of_removed_ones(client, topic):
    page = topic_page(client, topic)

    assert "No cards for the quiz." in visible_text(section_of(page, "notes"))
    assert SEARCH_HINT not in page
    for name in SECTIONS:
        assert SEARCH_HINT not in ask_for_card_lists(client, topic.id, section=name)


def test_a_list_with_cards_or_a_search_without_results_has_no_hint(client, web_db, topic):
    _, removed = add_note_cards(web_db, topic, "Bread?", "Wine?")
    removed.suspended = True
    web_db.commit()

    assert SEARCH_HINT not in topic_page(client, topic)
    assert SEARCH_HINT not in ask_for_card_lists(client, topic.id, "garum")


# --- Timeline questions ----------------------------------------------------------------------------


def add_timeline_cards(web_db, topic: Topic, *questions: str, **fields) -> list[Card]:
    source = make_source(web_db, topic)
    content = CONTENT_EXAMPLES[Kind.TIMELINE_ORDER]
    cards = [
        make_card(web_db, source, Kind.TIMELINE_ORDER, question=question, content=content, **fields)
        for question in questions
    ]
    web_db.commit()
    return cards


def give_a_timeline(web_db, topic: Topic) -> None:
    topic.categories = ["history"]
    web_db.commit()


def test_their_section_is_between_ai_chosen_and_left_out(client, web_db, topic):
    give_a_timeline(web_db, topic)

    page = topic_page(client, topic)

    panels = re.findall(r'<details class="[^"]*" id="(cards-[^"]*|left-out)"', page)
    assert panels == ["cards-notes", "cards-ai-chosen", "cards-timeline", "left-out"]


def test_timeline_questions_have_a_section_of_their_own_newest_first(client, web_db, topic):
    add_note_cards(web_db, topic, "Bread?")
    add_timeline_cards(web_db, topic, "Old times?", "New times?")

    page = topic_page(client, topic)
    update = ask_for_card_lists(client, topic.id, section="timeline")

    assert is_shown(page, "timeline")
    assert title_of(page, "timeline") == "Timeline questions (2)"
    assert questions_in(section_of(page, "timeline")) == ["New times?", "Old times?"]
    assert listed_questions(update) == ["New times?", "Old times?"]
    assert questions_in(section_of(page, "notes")) == ["Bread?"]
    assert places_of(update) == {"cards-timeline-title", "found-count-timeline"}


def test_the_kind_decides_before_the_ai_chosen_mark(client, web_db, topic):
    add_timeline_cards(web_db, topic, "Looked up times?", ai_chosen=True)

    page = topic_page(client, topic)

    assert title_of(page, "timeline") == "Timeline questions (1)"
    assert not is_shown(page, "ai-chosen")


def test_without_timeline_questions_their_section_is_not_shown(client, web_db, topic):
    give_a_timeline(web_db, topic)

    # It is on the page, hidden, so that the first questions can appear without a reload.
    assert not is_shown(topic_page(client, topic), "timeline")


def test_a_topic_without_a_timeline_or_such_questions_has_no_section_for_them(client, topic):
    assert 'id="cards-timeline"' not in topic_page(client, topic)


def test_removed_timeline_questions_are_found_in_their_section(client, web_db, topic):
    (card,) = add_timeline_cards(web_db, topic, "Old times?")
    client.post(f"/cards/{card.id}/remove")

    page = topic_page(client, topic)
    found = ask_for_card_lists(client, topic.id, "henry", "timeline")

    assert is_shown(page, "timeline")
    assert title_of(page, "timeline") == "Timeline questions (0)"
    assert listed_questions(found) == ["Old times?"]
    assert ">Put back</button>" in found
    assert questions_in(section_of(page, "notes")) == []


# --- The search ------------------------------------------------------------------------------------


def test_each_field_finds_the_cards_of_its_section_only(client, web_db, topic):
    _, left_out, removed = add_note_cards(web_db, topic, "Bread food?", "Detail food?", "Removed food?")
    left_out.set_aside, removed.suspended = True, True
    add_ai_chosen_cards(web_db, topic, "Garum food?")

    notes = ask_for_card_lists(client, topic.id, "food", "notes")
    ai_chosen = ask_for_card_lists(client, topic.id, "food", "ai-chosen")

    assert listed_questions(notes) == ["Bread food?", "Detail food?", "Removed food?"]
    assert listed_questions(ai_chosen) == ["Garum food?"]
    assert "3 cards found" in visible_text(notes)
    assert "1 card found" in visible_text(ai_chosen)


# --- What an answer brings -------------------------------------------------------------------------


def test_the_answers_for_the_two_sections_go_to_different_places(client, web_db, topic):
    add_note_cards(web_db, topic, "Bread?")
    add_ai_chosen_cards(web_db, topic, "Garum?")

    notes = places_of(ask_for_card_lists(client, topic.id, section="notes"))
    ai_chosen = places_of(ask_for_card_lists(client, topic.id, section="ai-chosen"))

    # After a tap both are asked for. Neither can then undo what the other one did.
    assert notes == {"cards-notes-title", "found-count-notes", "notes", "left-out-title", "left-out-list"}
    assert ai_chosen == {"cards-ai-chosen-title", "found-count-ai-chosen"}


def test_the_first_ai_chosen_cards_make_their_section_appear(client, web_db, topic):
    assert not is_shown(topic_page(client, topic), "ai-chosen")
    add_ai_chosen_cards(web_db, topic, "Garum?")

    update = ask_for_card_lists(client, topic.id, section="ai-chosen")

    assert is_shown(update, "ai-chosen")
    assert title_of(update, "ai-chosen") == "AI-chosen cards (1)"
    assert listed_questions(update) == ["Garum?"]


def test_an_unknown_section_is_404(client, topic):
    assert client.get(f"/topics/{topic.id}/cards/other").status_code == 404


# --- The style sheet -------------------------------------------------------------------------------


def test_the_style_sheet_hides_a_section_that_never_had_cards_and_keeps_a_field_in_place():
    style_sheet = (STATIC_DIR / "style.css").read_text()

    assert f".card-section:has([{NOT_SHOWN}])" in style_sheet
    assert ".page:has(.found-count:not(:empty))" in style_sheet
