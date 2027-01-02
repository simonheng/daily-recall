import re
from datetime import UTC, datetime

import pytest

from quiz.models import Card
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import load_content
from tests.factories import add_left_out_cards, make_card, make_example_card, make_source, make_topic
from tests.progress_page import ask_for_card_lists, says_cards_changed, visible_text
from tests.quiz_page import QuizPage, start_quiz

CHOICES = ["Our judgements", "Other people", "Bad luck", "The gods"]


def add_card(web_db, **card_fields) -> Card:
    topic = make_topic(web_db)
    source = make_source(web_db, topic)
    card = make_card(web_db, source, **card_fields)
    web_db.commit()
    return card


def reload(web_db, card_id: int) -> Card:
    web_db.expire_all()
    return web_db.get(Card, card_id)


def test_edit_form_shows_the_card(client, web_db):
    card = add_card(web_db)

    response = client.get(f"/cards/{card.id}/edit")

    assert "Where does our disturbance come from?" in response.text
    assert 'name="origin" value="topic"' in response.text
    assert '<div class="card-row" hx-target="this" hx-swap="outerHTML">' in response.text


def test_saving_from_the_topic_page_returns_the_updated_row(client, web_db):
    card = add_card(web_db)

    response = client.post(
        f"/cards/{card.id}", data={"question": "New question?", "answer": " New answer ", "origin": "topic"}
    )

    assert '<div class="card-row">' in response.text
    assert "New question?" in response.text
    saved = reload(web_db, card.id)
    assert saved.question == "New question?"
    assert saved.answer == "New answer"


def test_empty_question_is_not_saved(client, web_db):
    card = add_card(web_db)

    response = client.post(f"/cards/{card.id}", data={"question": " ", "answer": "Something"})

    assert "can&#39;t be empty" in response.text
    assert reload(web_db, card.id).question == "Where does our disturbance come from?"


def test_multiple_choice_answer_must_be_one_of_the_choices(client, web_db):
    card = add_card(web_db, kind=Kind.MULTIPLE_CHOICE, answer="Our judgements", choices=CHOICES)

    response = client.post(
        f"/cards/{card.id}",
        data={"question": "What disturbs us?", "answer": "Fate", "choices": CHOICES},
    )

    assert "must be exactly one of the four choices" in response.text
    assert reload(web_db, card.id).answer == "Our judgements"


@pytest.mark.parametrize(
    "choices",
    [
        ["Our judgements"] * 4,
        ["Our judgements", "Fate", "fate", "The gods"],
        ["Our judgements", "Fate", "Fate.", "The gods"],
        ["Our judgements", "Fate", "", "The gods"],
        ["Our judgements", "Fate", ".", "The gods"],
        ["Our judgements", "Fate", "The gods"],
    ],
    ids=["all the same", "other case", "with a full stop", "empty", "only a full stop", "three"],
)
def test_multiple_choice_needs_four_different_choices(client, web_db, choices):
    card = add_card(web_db, kind=Kind.MULTIPLE_CHOICE, answer="Our judgements", choices=CHOICES)

    response = client.post(
        f"/cards/{card.id}",
        data={"question": "What disturbs us?", "answer": "Our judgements", "choices": choices},
    )

    assert "A multiple-choice card needs four different choices, all filled in." in response.text
    assert reload(web_db, card.id).choices == CHOICES


def test_multiple_choice_choices_can_be_edited(client, web_db):
    card = add_card(web_db, kind=Kind.MULTIPLE_CHOICE, answer="Our judgements", choices=CHOICES)
    new_choices = ["Our judgements", "Fate", "Bad luck", "The gods"]

    client.post(
        f"/cards/{card.id}",
        data={"question": "What disturbs us?", "answer": "Our judgements", "choices": new_choices},
    )

    assert reload(web_db, card.id).choices == new_choices


def test_cancel_shows_the_row_again(client, web_db):
    card = add_card(web_db)

    response = client.get(f"/cards/{card.id}?origin=topic")

    assert '<div class="card-row">' in response.text
    assert "Edit" in response.text


@pytest.mark.parametrize(
    ("origin", "labels"),
    [
        ("topic", ["Edit", "Remove"]),
        ("question", ["Edit card", "Remove card"]),
        ("answer", ["Edit card", "Remove card"]),
    ],
)
def test_cancel_brings_back_what_the_edit_form_replaced(client, web_db, origin, labels):
    card = add_card(web_db)
    form = QuizPage(client, client.get(f"/cards/{card.id}/edit?origin={origin}"))
    assert form.find_button("Cancel").attributes["hx-get"] == f"/cards/{card.id}?origin={origin}"

    shown = form.tap("Cancel")

    assert shown.labels == labels
    assert shown.find_button("Edit").attributes["hx-get"] == f"/cards/{card.id}/edit?origin={origin}"
    assert ('<div class="card-row">' in shown.html) == (origin == "topic")


@pytest.mark.parametrize("query", ["", "?origin=", "?origin=settings"])
def test_cancel_without_a_known_origin_is_refused(client, web_db, query):
    card = add_card(web_db)

    assert client.get(f"/cards/{card.id}{query}").status_code == 422


def test_remove_suspends_the_card_and_says_that_the_cards_changed(client, web_db):
    card = add_card(web_db)

    response = client.post(f"/cards/{card.id}/remove")

    assert response.text == ""
    assert says_cards_changed(response)
    assert reload(web_db, card.id).suspended is True


@pytest.mark.parametrize("search", ["", "disturbance"])
def test_after_remove_the_lists_show_the_new_state(client, web_db, search):
    card = add_card(web_db)

    client.post(f"/cards/{card.id}/remove")

    lists = visible_text(ask_for_card_lists(client, card.topic_id, search))
    assert "Cards from your notes (0)" in lists
    assert "Pasted notes 0 cards" in lists
    # A removed card leaves the whole list. A search still finds it.
    assert ("Removed. It does not come up in a quiz. Put back" in lists) == bool(search)
    assert ("No cards for the quiz." in lists) == (not search)


@pytest.mark.parametrize("search", ["", "disturbance"])
def test_putting_a_removed_card_back_keeps_its_schedule(client, web_db, search):
    card = add_card(web_db)
    card.suspended, card.review_count, card.due = True, 3, datetime(2027, 3, 1, tzinfo=UTC)
    web_db.commit()
    schedule = (reload(web_db, card.id).due, card.review_count, card.fsrs_state)

    response = client.post(f"/cards/{card.id}/put-back")

    assert says_cards_changed(response)
    put_back_card = reload(web_db, card.id)
    assert put_back_card.is_active
    assert (put_back_card.due, put_back_card.review_count, put_back_card.fsrs_state) == schedule
    lists = visible_text(ask_for_card_lists(client, card.topic_id, search))
    assert "Cards from your notes (1)" in lists
    assert "From our own judgements. Edit Remove" in lists
    assert "Removed." not in lists


def test_unknown_card_is_404(client):
    assert client.get("/cards/999/edit").status_code == 404


# --- Putting a left-out card back ------------------------------------------------------------------


@pytest.fixture
def left_out_card(web_db) -> Card:
    source = make_source(web_db, make_topic(web_db))
    (card,) = add_left_out_cards(web_db, source, question="Detail 1?")
    return card


def put_back(client, card: Card):
    return client.post(f"/cards/{card.id}/put-back", headers={"HX-Request": "true"})


def test_a_left_out_card_has_the_button_to_put_it_back(client, left_out_card):
    page = client.get(f"/topics/{left_out_card.topic_id}").text

    button = (
        f'<button class="button button-small" hx-post="/cards/{left_out_card.id}/put-back" hx-swap="none">'
    )
    assert button in page


def test_putting_a_card_back_brings_the_lists_and_the_new_numbers(client, web_db):
    source = make_source(web_db, make_topic(web_db))
    (first,) = add_left_out_cards(web_db, source, question="Detail 1?")
    (second,) = add_left_out_cards(web_db, source, question="Detail 2?")
    assert "0 cards · 2 left out" in visible_text(client.get(f"/topics/{first.topic_id}").text)

    response = put_back(client, first)

    assert response.text == ""
    assert says_cards_changed(response)
    assert reload(web_db, first.id).set_aside is False
    assert reload(web_db, second.id).set_aside is True
    lists = visible_text(ask_for_card_lists(client, first.topic_id))
    assert "1 card · 1 left out" in lists
    assert "Cards from your notes (1)" in lists
    assert "Left out (1)" in lists
    assert "Detail 1? From our own judgements. Edit Remove" in lists
    assert "Detail 2? From our own judgements. Left out as a small detail. Put back" in lists


def test_putting_a_card_back_twice_changes_nothing(client, web_db, left_out_card):
    card = left_out_card
    put_back(client, card)
    lists_after_one = ask_for_card_lists(client, card.topic_id)

    put_back(client, card)

    assert ask_for_card_lists(client, card.topic_id) == lists_after_one
    assert "Left out (0)" in lists_after_one
    assert reload(web_db, card.id).set_aside is False


def test_putting_back_forgets_the_other_answer(client, web_db, left_out_card):
    card = left_out_card
    card.other_answer = "The new oven made better bread."
    web_db.commit()

    put_back(client, card)

    put_back_card = reload(web_db, card.id)
    assert (put_back_card.set_aside, put_back_card.other_answer) == (False, "")
    assert "new oven" not in ask_for_card_lists(client, card.topic_id)


def test_putting_back_an_unknown_card_is_404(client):
    assert client.post("/cards/999/put-back").status_code == 404


def test_a_card_that_was_put_back_is_in_the_quiz(client, left_out_card):
    assert "Start today's quiz" not in visible_text(client.get("/").text)

    put_back(client, left_out_card)

    assert "Detail 1?" in start_quiz(client).text


# --- Cards with content ---------------------------------------------------------------------------


def add_example(web_db, kind: str) -> Card:
    card = make_example_card(web_db, kind)
    web_db.commit()
    return card


def edit(client, card: Card, texts: list[str], **fields):
    return client.post(f"/cards/{card.id}", data={"question": card.question, "texts": texts, **fields})


def test_edit_form_has_one_field_per_text(client, web_db):
    card = add_example(web_db, Kind.ORDER_EVENTS)

    page = client.get(f"/cards/{card.id}/edit").text

    assert page.count('name="texts"') == 3
    assert "Event 1" in page
    assert "Nineveh is destroyed" in page
    assert 'name="answer"' not in page  # it is made from the events


@pytest.mark.parametrize(
    "kind", [Kind.MULTIPLE_CHOICE, Kind.FREE_TEXT, Kind.WHO_AM_I, Kind.COMPARE_TOPICS, Kind.DEFEND_VIEW]
)
def test_edit_form_has_an_answer_when_it_is_not_made_from_the_content(client, web_db, kind):
    card = add_example(web_db, kind)

    assert 'name="answer"' in client.get(f"/cards/{card.id}/edit").text


@pytest.mark.parametrize(
    ("kind", "texts", "new_answer"),
    [
        (Kind.ORDER_EVENTS, ["One", "Two", "Three"], "1. One\n2. Two\n3. Three"),
        (Kind.MATCH_PAIRS, ["A", "1", "B", "2", "C", "3"], "A → 1\nB → 2\nC → 3"),
        (Kind.SORT_GROUPS, ["Old", "New", "a", "b", "c", "d"], "Old: a; c\nNew: b; d"),
        (Kind.SPOT_MISTAKE, ["Things", "Words"], "“Words” should be “Things”"),
        (Kind.TIMELINE_ORDER, ["A", "1", "B", "2", "C", "3"], "1 → A\n2 → B\n3 → C"),
    ],
)
def test_editing_the_texts_also_changes_the_answer(client, web_db, kind, texts, new_answer):
    card = add_example(web_db, kind)
    old_quote = card.source_quote

    response = edit(client, card, texts)

    assert '<div class="card-row">' in response.text
    saved = reload(web_db, card.id)
    assert saved.answer == new_answer
    assert list(load_content(saved).editable_texts().values()) == texts
    assert saved.source_quote == old_quote


def test_edit_form_shows_the_passage_but_has_no_field_for_it(client, web_db):
    card = add_example(web_db, Kind.SPOT_MISTAKE)

    page = client.get(f"/cards/{card.id}/edit").text

    assert f'<p class="multiline">{card.content["passage"]}</p>' in page
    assert page.count(card.content["passage"]) == 1  # so it is in no field
    assert page.count('name="texts"') == 2


@pytest.mark.parametrize(
    "texts",
    [
        ["Words do not touch the soul.", "the soul", "our body"],  # a tab from before the change
        ["Words do not touch the soul.", "our body"],
    ],
)
def test_a_passage_sent_anyway_changes_nothing(client, web_db, texts):
    card = add_example(web_db, Kind.SPOT_MISTAKE)
    old_content = card.content

    edit(client, card, texts)

    assert reload(web_db, card.id).content == old_content


def test_editing_a_clue_and_the_answer(client, web_db):
    card = add_example(web_db, Kind.WHO_AM_I)

    edit(client, card, ["Clue A", "Clue B", "Clue C"], answer="Seneca")

    saved = reload(web_db, card.id)
    assert saved.answer == "Seneca"
    assert list(load_content(saved).editable_texts().values()) == ["Clue A", "Clue B", "Clue C"]
    assert load_content(saved).quotes() == load_content(card).quotes()


def test_a_clue_can_not_contain_the_answer(client, web_db):
    card = add_example(web_db, Kind.WHO_AM_I)

    response = edit(client, card, ["Clue A", "Clue B", "I am the great Seneca"], answer="Seneca")

    assert "A clue gives the answer away" in response.text
    assert "I am the great Seneca" in response.text  # what I typed is still there
    saved = reload(web_db, card.id)
    assert saved.answer == "Marcus Aurelius"
    assert load_content(saved).clues[0].text == "I wrote only for myself."


def test_an_edit_that_breaks_the_question_keeps_what_i_typed(client, web_db):
    card = add_example(web_db, Kind.ORDER_EVENTS)

    response = edit(client, card, ["Same", "Same", "Something new"], question="A new question")

    assert "The events must all be different." in response.text
    assert "Something new" in response.text
    assert "A new question" in response.text
    saved = reload(web_db, card.id)
    assert saved.question == "What goes where?"
    assert load_content(saved).events[0].text == "Ashur becomes a city"


def test_an_empty_text_is_not_saved(client, web_db):
    card = add_example(web_db, Kind.MATCH_PAIRS)

    response = edit(client, card, ["A", "", "B", "2", "C", "3"])

    assert "Match 1 can&#39;t be empty." in response.text


def test_why_an_edit_is_not_saved_is_right_above_save_and_cancel(client, web_db):
    card = add_example(web_db, Kind.MATCH_PAIRS)

    response = edit(client, card, ["A", "", "B", "2", "C", "3"])

    assert response.text.count('class="error"') == 1
    assert re.search(r'<p class="error" role="alert">[^<]*</p>\s*<div class="row-actions">', response.text)


@pytest.mark.parametrize("texts", [[], ["One"], ["One", "Two", "Three", "Four"]])
def test_a_form_that_does_not_fit_the_card_is_refused(client, web_db, texts):
    card = add_example(web_db, Kind.ORDER_EVENTS)

    assert edit(client, card, texts).status_code == 422


def test_card_row_shows_a_solution_line_by_line(client, web_db):
    card = add_example(web_db, Kind.ORDER_EVENTS)

    page = client.get(f"/cards/{card.id}?origin=topic").text

    solution = "1. Ashur becomes a city\n2. Nineveh becomes the capital\n3. Nineveh is destroyed"
    assert f'<p class="multiline">{solution}</p>' in page


# --- Editing during the quiz -----------------------------------------------------------------------

NEW_TEXTS = {"question": "New question?", "answer": "New answer"}


def test_the_edit_form_opens_outside_the_answer_form_in_place_of_the_card_tools(client, web_db):
    add_example(web_db, Kind.FREE_TEXT)
    question_page = start_quiz(client)
    answer_page = question_page.tap("I don't know")

    for page in (question_page, answer_page):
        edit_button = page.find_button("Edit card")
        assert edit_button.form is None
        assert edit_button.attributes["hx-target"] == "closest .card-tools"
        assert edit_button.attributes["hx-swap"] == "outerHTML"
        assert '<div class="card-tools" hx-target="this" hx-swap="outerHTML">' in page.tap("Edit card").html


@pytest.mark.parametrize("answers", [[], ["I don't know"]])
def test_cancel_during_the_quiz_only_brings_back_the_card_tools(client, web_db, answers):
    add_example(web_db, Kind.FREE_TEXT)
    page = start_quiz(client)
    for answer in answers:
        page = page.tap(answer)

    tools = page.tap("Edit card").tap("Cancel")

    assert tools.text == "Edit card Remove card"
    assert tools.find_button("Edit card").attributes == page.find_button("Edit card").attributes


def test_saving_below_a_question_shows_the_question_with_the_new_texts(client, web_db):
    card = add_example(web_db, Kind.FREE_TEXT)
    form = start_quiz(client).tap("Edit card")

    response = client.post(f"/cards/{card.id}", data=form.form_data(form.find_button("Save"), NEW_TEXTS))

    assert response.headers["HX-Redirect"] == "/quiz"
    page = QuizPage(client, client.get("/quiz"))
    assert "New question?" in page.text
    assert "Check my answer" in page.labels


def test_saving_below_an_answer_leaves_the_rating_to_do(client, web_db, saved_reviews, fake_provider):
    card = add_example(web_db, Kind.FREE_TEXT)
    fake_provider.queue({"verdict": "partial", "feedback": "Almost."})
    answer_page = start_quiz(client).tap("Check my answer", answer_text="My own words")

    tools = answer_page.tap("Edit card").tap("Save", **NEW_TEXTS)

    assert tools.text.startswith("Your change is saved.")
    assert tools.labels == ["Edit card", "Remove card"]
    assert reload(web_db, card.id).question == "New question?"
    assert "Today's quiz is done." in answer_page.rate("Well").text
    assert [review.answer_text for review in saved_reviews()] == ["My own words"]


def test_saving_below_a_rated_answer_does_not_go_to_the_next_card(client, web_db):
    card = add_example(web_db, Kind.MATCH_PAIRS)
    client.post("/quiz/start")
    placements = {"card_id": card.id, "placements": [0, 1, 2]}
    answer_page = QuizPage(client, client.post("/quiz/check", data=placements))
    assert "This card comes back in 2 days." in answer_page.text

    form = answer_page.tap("Edit card")
    new_texts = {"question": "New question?", "texts": ["A", "1", "B", "2", "C", "3"]}
    response = client.post(f"/cards/{card.id}", data=form.form_data(form.find_button("Save")) | new_texts)

    assert "HX-Redirect" not in response.headers
    assert QuizPage(client, response).text.startswith("Your change is saved.")
    assert reload(web_db, card.id).question == "New question?"


def test_a_problem_with_an_edit_during_the_quiz_is_shown_in_the_form(client, web_db):
    add_example(web_db, Kind.FREE_TEXT)
    form = start_quiz(client).tap("I don't know").tap("Edit card")

    form = form.tap("Save", question="New question?", answer=" ")

    assert "can't be empty" in form.text
    assert "New question?" in form.text
    assert form.tap("Save", **NEW_TEXTS).text.startswith("Your change is saved.")


def test_edit_form_of_a_timeline_question_has_a_name_and_a_time_per_thing(client, web_db):
    card = add_example(web_db, Kind.TIMELINE_ORDER)

    page = client.get(f"/cards/{card.id}/edit").text

    assert page.count('name="texts"') == 6
    assert "Name 1" in page
    assert "When 1" in page
    assert 'name="answer"' not in page
