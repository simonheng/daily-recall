"""The field "Search cards" on the page Topics, and what can be done with the cards it finds."""

import html
import re

import pytest

from quiz.models import Card
from quiz.question_types.kinds import Kind
from tests.factories import make_ai_chosen_card, make_card, make_example_card, make_source, make_topic
from tests.progress_page import visible_text
from tests.quiz_page import QuizPage

REMOVED_LINE = "Removed. It does not come up in a quiz."
SMALL_DETAIL_LINE = "Left out as a small detail."


def add_card(web_db, **card_fields) -> Card:
    source = make_source(web_db, make_topic(web_db, title="Assyria"))
    card = make_card(web_db, source, **card_fields)
    web_db.commit()
    return card


def reload(web_db, card_id: int) -> Card:
    web_db.expire_all()
    return web_db.get(Card, card_id)


def topics_page(client, search: str | None = None) -> str:
    params = {} if search is None else {"search": search}
    response = client.get("/topics", params=params)
    assert response.status_code == 200
    return response.text


def results_of(page: str) -> str:
    """What is between the search form and the list of topics."""
    return page.split('<div id="found-cards">')[1].split('<ul class="topic-list">')[0]


def number_line(page: str) -> str:
    (text,) = re.findall(r'<p class="hint" id="found-count" role="status">(.*?)</p>', page, re.DOTALL)
    return " ".join(text.split())


def result(client, search: str = "disturbance") -> QuizPage:
    """The row of the one card that the search finds, with its buttons."""
    response = client.get("/topics", params={"search": search})
    row = QuizPage(client, response)
    row.html = results_of(response.text)
    # The button of "Add a topic" is not of the row.
    row.buttons = [button for button in row.buttons if button.label != "Add topic"]
    return row


# --- The field and the number ----------------------------------------------------------------------


def test_without_topics_there_is_no_field(client):
    page = topics_page(client, "disturbance")

    assert "Search cards" not in page
    assert 'type="search"' not in page
    assert "found-cards" not in page


def test_the_field_stands_above_the_topics_with_a_label(client, web_db):
    add_card(web_db)

    page = topics_page(client)

    assert '<label class="label" for="search">Search cards</label>' in page
    assert '<input id="search" type="search" name="search" value="" autocomplete="off">' in page
    assert page.index('type="search"') < page.index('<ul class="topic-list">') < page.index("Add a topic")


@pytest.mark.parametrize("search", [None, "", "a", "?!", "   "])
def test_without_a_search_there_is_no_number_and_no_panel(client, web_db, search):
    add_card(web_db)

    page = topics_page(client, search)

    assert number_line(page) == ""
    assert results_of(page).strip() == "</div>"


def test_the_results_follow_while_typing_and_are_outside_the_form(client, web_db):
    add_card(web_db)

    page = topics_page(client, "disturbance")

    (form,) = re.findall(r'<form[^>]*role="search".*?</form>', page, re.DOTALL)
    for attribute in [
        'action="/topics"',
        'hx-get="/topics"',
        'hx-trigger="submit, input delay:300ms"',
        'hx-sync="this:replace"',
        'hx-target="#found-cards"',
        'hx-select="#found-cards"',
        'hx-swap="outerHTML"',
        'hx-select-oob="#found-count:innerHTML"',
        'hx-replace-url="true"',
        'hx-history="false"',
    ]:
        assert attribute in form
    assert 'id="found-count"' in form
    assert "found-cards" not in form.replace('"#found-cards"', "")
    assert "card-row" not in form
    assert page.index("</form>") < page.index('<div id="found-cards">')


@pytest.mark.parametrize(
    ("card_count", "expected"),
    [
        (0, "No cards found"),
        (1, "1 card found"),
        (12, "12 cards found"),
        (50, "50 cards found"),
        (51, "51 cards found. These are the first 50."),
    ],
)
def test_the_field_is_filled_in_and_the_number_and_rows_are_shown(client, web_db, card_count, expected):
    source = make_source(web_db, make_topic(web_db))
    for number in range(card_count):
        make_card(web_db, source, question=f"Where is palace {number}?")
    web_db.commit()

    page = topics_page(client, "where palace")

    assert 'name="search" value="where palace"' in page
    assert number_line(page) == expected
    assert results_of(page).count('class="card-row"') == min(card_count, 50)
    assert ('class="panel"' in results_of(page)) == (card_count > 0)


def test_what_is_typed_is_shown_as_text(client, web_db):
    add_card(web_db)

    page = topics_page(client, '<b>"disturbance')

    assert "<b>" not in page
    assert 'value="&lt;b&gt;&#34;disturbance"' in page


# --- A result --------------------------------------------------------------------------------------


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
    card = add_card(web_db)
    card.set_aside, card.suspended, card.other_answer = set_aside, suspended, other_answer
    web_db.commit()

    row = result(client)

    text = visible_text(row.html)
    assert text.startswith("Assyria · Free text Where does our disturbance come from?")
    assert text.endswith(" ".join(filter(None, ["From our own judgements.", line, *labels])))
    assert row.labels == labels


def test_a_card_of_a_switched_off_type_can_be_edited_and_removed(client, web_db):
    add_card(web_db)
    client.post("/settings/questions", data={"questions_per_day": "10", "kinds": [Kind.MULTIPLE_CHOICE]})

    assert result(client).labels == ["Edit", "Remove"]


def test_an_ai_chosen_card_has_its_mark(client, web_db):
    make_ai_chosen_card(web_db, make_source(web_db, make_topic(web_db, title="Rome"), ai_chosen=True))
    web_db.commit()

    row = result(client, "tomatoes")

    assert "Rome · Multiple choice · * AI-chosen" in visible_text(row.html)


def test_a_comparison_names_both_topics(client, web_db):
    make_example_card(web_db, Kind.COMPARE_TOPICS)
    web_db.commit()

    row = result(client)

    assert "Meditations · Compare across topics · with The Republic" in visible_text(row.html)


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

    row = result(client, search)

    question = row.html.index(html.escape(card.question, quote=False))
    answer = row.html.index('<p class="multiline">')
    assert question < row.html.index(shown) < answer


# --- What can be done with a result ----------------------------------------------------------------


def assert_is_the_row(client, response, labels: list[str], sends_count: bool = False) -> QuizPage:
    """The answer is the row of the search, not the page. Only Remove and Put back send something for another
    place: the number of cards of the topic.
    """
    row = QuizPage(client, response)
    assert row.html.count('class="card-row"') == 1
    assert "<html" not in row.html
    assert row.html.count("hx-swap-oob") == int(sends_count)
    assert visible_text(row.html).startswith("Assyria · ")
    assert row.labels == labels
    return row


def test_remove_in_a_result_leaves_the_row_which_then_says_removed(client, web_db):
    card = add_card(web_db)
    button = result(client).find_button("Remove")
    assert button.attributes["hx-post"] == f"/cards/{card.id}/remove?origin=search"
    assert button.attributes["hx-target"] == f"#card-{card.id}"
    assert button.attributes["hx-swap"] == "outerHTML"
    assert button.attributes["hx-confirm"] == "Remove this card from all quizzes?"

    response = client.post(button.attributes["hx-post"])

    row = assert_is_the_row(client, response, ["Put back"], sends_count=True)
    assert REMOVED_LINE in visible_text(row.html)
    assert reload(web_db, card.id).suspended is True


@pytest.mark.parametrize(("state", "line"), [("suspended", REMOVED_LINE), ("set_aside", SMALL_DETAIL_LINE)])
def test_put_back_in_a_result_gives_the_row_of_a_normal_card(client, web_db, state, line):
    card = add_card(web_db)
    setattr(card, state, True)
    web_db.commit()
    button = result(client).find_button("Put back")
    assert button.attributes["hx-post"] == f"/cards/{card.id}/put-back?origin=search"
    assert button.attributes["hx-target"] == "closest .card-row"

    response = client.post(button.attributes["hx-post"])

    row = assert_is_the_row(client, response, ["Edit", "Remove"], sends_count=True)
    assert line not in visible_text(row.html)
    assert reload(web_db, card.id).is_active


def topic_count(page: str, topic_id: int) -> str:
    """The number of cards of one topic, as its tag."""
    (tag,) = re.findall(rf'<span class="topic-count" id="topic-count-{topic_id}".*?</span>', page)
    return tag


@pytest.mark.parametrize(
    ("action", "is_removed", "before", "after"),
    [("remove", False, "2 cards", "1 card"), ("put-back", True, "1 card", "2 cards")],
)
def test_remove_and_put_back_in_a_result_send_the_new_number_of_cards_of_the_topic(
    client, web_db, action, is_removed, before, after
):
    card = add_card(web_db)
    make_card(web_db, card.source, question="Another one?")
    card.suspended = is_removed
    web_db.commit()
    assert visible_text(topic_count(topics_page(client), card.topic_id)) == before

    response = client.post(f"/cards/{card.id}/{action}?origin=search")

    sent = topic_count(response.text, card.topic_id)
    assert visible_text(sent) == after
    assert ' hx-swap-oob="true"' in sent
    # The same as in the list, which a reload shows.
    assert sent.replace(' hx-swap-oob="true"', "") == topic_count(topics_page(client), card.topic_id)


def test_edit_and_cancel_in_a_result(client, web_db):
    card = add_card(web_db)
    button = result(client).find_button("Edit")
    assert button.attributes["hx-get"] == f"/cards/{card.id}/edit?origin=search"
    assert button.attributes["hx-target"] == f"#card-{card.id}"

    form = QuizPage(client, client.get(button.attributes["hx-get"]))

    assert '<div class="card-row" hx-target="this" hx-swap="outerHTML">' in form.html
    assert 'name="origin" value="search"' in form.html
    cancel = form.find_button("Cancel")
    assert cancel.attributes["hx-get"] == f"/cards/{card.id}?origin=search"
    response = client.get(cancel.attributes["hx-get"])
    assert_is_the_row(client, response, ["Edit", "Remove"])


def test_save_in_a_result_gives_the_new_row(client, web_db):
    card = add_card(web_db)
    data = {"question": "New question?", "answer": "New answer", "origin": "search"}

    response = client.post(f"/cards/{card.id}", data=data)

    row = assert_is_the_row(client, response, ["Edit", "Remove"])
    assert "New question?" in row.html
    assert reload(web_db, card.id).question == "New question?"


def test_a_refused_save_in_a_result_keeps_the_form_and_then_saves_to_a_row(client, web_db):
    card = add_card(web_db)
    form = QuizPage(client, client.get(f"/cards/{card.id}/edit?origin=search"))

    refused = form.tap("Save", question="New question?", answer=" ")

    assert "can't be empty" in refused.text
    assert '<div class="card-row" hx-target="this" hx-swap="outerHTML">' in refused.html
    assert 'name="origin" value="search"' in refused.html
    response = client.post(
        f"/cards/{card.id}", data={"question": "New question?", "answer": "New", "origin": "search"}
    )
    assert_is_the_row(client, response, ["Edit", "Remove"])


@pytest.mark.parametrize("action", ["remove", "put-back"])
def test_an_unknown_origin_of_remove_and_put_back_is_refused(client, web_db, action):
    card = add_card(web_db)

    assert client.post(f"/cards/{card.id}/{action}?origin=quiz").status_code == 422
    assert reload(web_db, card.id).suspended is False
