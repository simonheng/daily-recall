"""A list of cards on the page of a topic: folded, with the field "Search cards" on top, and what it gets.
Shown with "Cards from your notes"; what differs between the sections is in test_web_card_sections.py.
"""

import html
import re

import pytest

from quiz.question_types.kinds import Kind
from tests.factories import make_card, make_example_card, make_source, make_topic
from tests.progress_page import ask_for_card_lists, visible_text
from tests.quiz_page import Button, PageReader

REMOVED_LINE = "Removed. It does not come up in a quiz."
SMALL_DETAIL_LINE = "Left out as a small detail."


def add_cards(web_db, *questions: str):
    """A topic with a card for every question."""
    source = make_source(web_db, make_topic(web_db, title="Assyria"))
    cards = [make_card(web_db, source, question=question) for question in questions]
    web_db.commit()
    return source.topic, cards


def topic_page(client, topic_id: int) -> str:
    response = client.get(f"/topics/{topic_id}")
    assert response.status_code == 200
    return response.text


def list_on_page(page: str) -> str:
    """What is in the panel "Cards from your notes" below the search form."""
    return page.split('<div class="card-list" id="card-list-notes">')[1].split("</details>")[0]


def list_in_update(update: str) -> str:
    """What takes the place of the list: everything before the parts that go elsewhere."""
    return update.split('<span id="cards-notes-title"')[0]


def left_out_rows_in_update(update: str) -> str:
    start = update.index('id="left-out-list" hx-swap-oob="innerHTML">')
    return update[start : update.index('id="found-count-notes"')]


def number_line(update: str) -> str:
    (text,) = re.findall(r'<p id="found-count-notes" hx-swap-oob="innerHTML">(.*?)</p>', update, re.DOTALL)
    return " ".join(text.split())


def rows(part: str) -> list[str]:
    return part.split('<div class="card-row">')[1:]


def buttons_of(part: str) -> list[Button]:
    return PageReader(part).buttons


# --- The panel and the field -----------------------------------------------------------------------


def test_the_panel_is_folded_and_has_its_number(client, web_db):
    topic, _ = add_cards(web_db, "First palace?", "Second palace?")

    page = topic_page(client, topic.id)

    assert '<details class="panel folded card-section" id="cards-notes">' in page
    assert '<summary><span id="cards-notes-title">Cards from your notes (2)</span></summary>' in page
    assert re.search(r"<details[^>]* open", page) is None


def test_the_labelled_field_stands_before_the_list_and_outside_its_rows(client, web_db):
    topic, _ = add_cards(web_db, "Which palace?")

    page = topic_page(client, topic.id)

    (form,) = re.findall(r'<form[^>]*id="card-search-notes".*?</form>', page, re.DOTALL)
    for attribute in [
        'role="search"',
        f'hx-get="/topics/{topic.id}/cards/notes"',
        'hx-trigger="submit, input delay:300ms, cards-changed from:body"',
        'hx-sync="this:replace"',
        'hx-target="#card-list-notes"',
        'hx-swap="innerHTML"',
    ]:
        assert attribute in form
    assert '<label class="label" for="search-notes">Search cards</label>' in form
    assert '<input id="search-notes" type="search" name="search" autocomplete="off">' in form
    assert '<p class="hint found-count" id="found-count-notes" role="status"></p>' in form
    assert "card-row" not in form
    assert page.index('id="cards-notes"') < page.index(form) < page.index('id="card-list-notes"')


@pytest.mark.parametrize("search", ["", "a", "?!", "   "])
def test_without_a_search_all_active_cards_are_listed_and_there_is_no_number(client, web_db, search):
    topic, cards = add_cards(web_db, "First palace?", "Second palace?", "A removed palace?")
    cards[2].suspended = True
    web_db.commit()

    update = ask_for_card_lists(client, topic.id, search)

    # Without even white space: the style sheet makes room below the results while the number is not :empty.
    assert '<p id="found-count-notes" hx-swap-oob="innerHTML"></p>' in update
    for part in (list_in_update(update), list_on_page(topic_page(client, topic.id))):
        assert len(rows(part)) == 2
        assert "First palace?" in part
        assert "A removed palace?" not in part


@pytest.mark.parametrize(
    ("card_count", "expected"),
    [(0, "No cards found"), (1, "1 card found"), (12, "12 cards found"), (51, "51 cards found")],
)
def test_with_a_search_the_list_has_the_cards_found_and_their_number(client, web_db, card_count, expected):
    palaces = [f"Where is palace {number}?" for number in range(card_count)]
    topic, _ = add_cards(web_db, "Who was king?", *palaces)

    update = ask_for_card_lists(client, topic.id, "where palace")

    assert number_line(update) == expected
    assert len(rows(list_in_update(update))) == card_count
    assert "Who was king?" not in list_in_update(update)
    assert "No cards for the quiz." not in update


def test_the_search_is_only_for_this_topic(client, web_db):
    topic, _ = add_cards(web_db, "Which palace?")
    add_cards(web_db, "Another palace?")

    update = ask_for_card_lists(client, topic.id, "palace")

    assert number_line(update) == "1 card found"
    assert "Another palace?" not in update


# --- A row -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("set_aside", "suspended", "other_answer", "line", "labels"),
    [
        (False, False, "", "", ["Edit", "Remove"]),
        (True, False, "", SMALL_DETAIL_LINE, ["Put back"]),
        (True, False, "Fate.", "Left out because another answer may be right too: “Fate.”", ["Put back"]),
        (False, True, "", REMOVED_LINE, ["Put back"]),
        (True, True, "Fate.", REMOVED_LINE, ["Put back"]),
    ],
)
def test_each_state_has_its_line_and_buttons(
    client, web_db, set_aside, suspended, other_answer, line, labels
):
    topic, (card,) = add_cards(web_db, "Which palace?")
    card.set_aside, card.suspended, card.other_answer = set_aside, suspended, other_answer
    web_db.commit()

    update = ask_for_card_lists(client, topic.id, "palace")

    (row,) = rows(list_in_update(update))
    text = visible_text(row)
    assert text.startswith("Free text Which palace?")
    assert text.endswith(" ".join(filter(None, ["From our own judgements.", line, *labels])))
    assert [button.label for button in buttons_of(list_in_update(update))] == labels


def test_the_buttons_of_a_row(client, web_db):
    topic, (active, removed) = add_cards(web_db, "Which palace?", "A removed palace?")
    removed.suspended = True
    web_db.commit()

    update = ask_for_card_lists(client, topic.id, "palace")

    edit, remove, put_back = buttons_of(list_in_update(update))
    assert edit.attributes["hx-get"] == f"/cards/{active.id}/edit?origin=topic"
    assert edit.attributes["hx-target"] == "closest .card-row"
    assert edit.attributes["hx-swap"] == "outerHTML"
    assert remove.attributes["hx-post"] == f"/cards/{active.id}/remove"
    assert remove.attributes["hx-swap"] == "none"
    assert remove.attributes["hx-confirm"] == "Remove this card from all quizzes?"
    assert put_back.attributes["hx-post"] == f"/cards/{removed.id}/put-back"
    assert put_back.attributes["hx-swap"] == "none"


@pytest.mark.parametrize(
    ("kind", "search", "shown"),
    [
        (Kind.WHO_AM_I, "empire", '<ol class="clues">'),
        (Kind.SPOT_MISTAKE, "themselves", '<p class="passage">'),
    ],
)
def test_clues_and_passage_stand_between_question_and_answer(client, web_db, kind, search, shown):
    card = make_example_card(web_db, kind)
    web_db.commit()

    found = list_in_update(ask_for_card_lists(client, card.topic_id, search))
    listed = list_on_page(topic_page(client, card.topic_id))

    for row in (found, listed):
        question = row.index(html.escape(card.question, quote=False))
        answer = row.index('<p class="multiline">')
        assert question < row.index(shown) < answer


# --- What else the answer brings -------------------------------------------------------------------


def test_the_answer_has_the_titles_the_notes_and_the_left_out_cards(client, web_db):
    topic, (_, detail, removed) = add_cards(web_db, "Which palace?", "A detail?", "A removed palace?")
    detail.set_aside = True
    removed.suspended = True
    web_db.commit()

    update = ask_for_card_lists(client, topic.id, "palace")

    assert '<span id="cards-notes-title" hx-swap-oob="true">Cards from your notes (1)</span>' in update
    assert '<span id="left-out-title" hx-swap-oob="true">Left out (1)</span>' in update
    assert '<div id="notes" hx-swap-oob="true">' in update
    assert "1 card · 1 left out" in visible_text(update)
    # The left-out cards whatever is searched for, and not the removed ones.
    (row,) = rows(left_out_rows_in_update(update))
    assert "A detail?" in row
    # The panels stay open or folded, and the field keeps its text and the focus.
    for untouched in ["<details", "<form", "<input", "<textarea", 'id="cards-notes"', 'id="left-out"']:
        assert untouched not in update


def test_what_is_typed_is_not_in_the_answer(client, web_db):
    topic, _ = add_cards(web_db, "Which palace?")

    update = ask_for_card_lists(client, topic.id, '<b>"zebra')

    assert "<b>" not in update
    assert "zebra" not in update


def test_the_cards_of_an_unknown_topic_are_404(client):
    assert client.get("/topics/999/cards/notes").status_code == 404


@pytest.mark.parametrize("state", ["suspended", "set_aside"])
def test_without_active_cards_the_field_still_finds_the_others(client, web_db, state):
    topic, (card,) = add_cards(web_db, "Which palace?")
    setattr(card, state, True)
    web_db.commit()

    page = topic_page(client, topic.id)

    assert '<span id="cards-notes-title">Cards from your notes (0)</span>' in page
    assert "No cards for the quiz." in list_on_page(page)
    assert "No cards for the quiz." in list_in_update(ask_for_card_lists(client, topic.id))
    found = list_in_update(ask_for_card_lists(client, topic.id, "palace"))
    assert len(rows(found)) == 1
    assert "No cards for the quiz." not in found


# --- The page Topics -------------------------------------------------------------------------------


def test_the_page_topics_has_no_search(client, web_db):
    add_cards(web_db, "Which palace?")

    page = client.get("/topics").text

    assert 'type="search"' not in page
    assert "Search cards" not in page
    assert client.get("/topics", params={"search": "palace"}).text == page
