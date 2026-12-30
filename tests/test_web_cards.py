import pytest

from quiz.models import Card
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import load_content
from tests.factories import make_card, make_example_card, make_source, make_topic
from tests.progress_page import visible_text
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

    assert f'id="card-{card.id}"' in response.text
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

    assert f'id="card-{card.id}"' in response.text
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
    assert (f'id="card-{card.id}"' in shown.html) == (origin == "topic")


@pytest.mark.parametrize("query", ["", "?origin=", "?origin=settings"])
def test_cancel_without_a_known_origin_is_refused(client, web_db, query):
    card = add_card(web_db)

    assert client.get(f"/cards/{card.id}{query}").status_code == 422


def test_remove_suspends_the_card_and_drops_the_row(client, web_db):
    card = add_card(web_db)

    response = client.post(f"/cards/{card.id}/remove")

    assert response.text == ""
    assert reload(web_db, card.id).suspended is True


def test_the_remove_button_of_the_topic_page_drops_its_row(client, web_db):
    card = add_card(web_db)
    button = QuizPage(client, client.get(f"/cards/{card.id}?origin=topic")).find_button("Remove")
    assert button.attributes["hx-post"] == f"/cards/{card.id}/remove?origin=topic"

    response = client.post(button.attributes["hx-post"])

    assert response.text == ""
    assert reload(web_db, card.id).suspended is True


def test_unknown_card_is_404(client):
    assert client.get("/cards/999/edit").status_code == 404


# --- Putting a left-out card back ------------------------------------------------------------------


def add_left_out_cards(web_db, count: int) -> list[Card]:
    source = make_source(web_db, make_topic(web_db))
    cards = [make_card(web_db, source, question=f"Detail {number}?") for number in range(1, count + 1)]
    for card in cards:
        card.set_aside = True
    web_db.commit()
    return cards


def put_back(client, card: Card):
    return client.post(f"/cards/{card.id}/put-back", headers={"HX-Request": "true"})


def test_the_button_takes_the_place_of_its_row(client, web_db):
    (card,) = add_left_out_cards(web_db, 1)

    page = client.get(f"/topics/{card.topic_id}").text

    button = (
        f'<button class="button button-small" hx-post="/cards/{card.id}/put-back?origin=topic"\n'
        '            hx-target="closest .card-row" hx-swap="outerHTML">Put back</button>'
    )
    assert button in page
    assert f'id="card-{card.id}"' not in page


def test_putting_a_card_back_brings_the_lists_and_the_new_numbers(client, web_db):
    first, second = add_left_out_cards(web_db, 2)
    page = client.get(f"/topics/{first.topic_id}").text
    assert "0 cards · 2 left out" in visible_text(page)

    response = put_back(client, first)

    assert reload(web_db, first.id).set_aside is False
    assert reload(web_db, second.id).set_aside is True
    assert '<section class="panel" id="cards" hx-swap-oob="true">' in response.text
    assert "Cards (1)" in response.text
    assert f'id="card-{first.id}"' in response.text
    assert '<span id="left-out-title" hx-swap-oob="true">Left out (1)</span>' in response.text
    assert 'id="left-out-title"' in page
    assert '<div id="notes" hx-swap-oob="true">' in response.text
    assert 'id="notes"' in page
    assert "1 card · 1 left out" in visible_text(response.text)
    # Nothing is left for the row that was tapped, and the panel stays as it is.
    assert "Detail 2?" not in response.text
    assert "Put back" not in response.text
    assert "<details" not in response.text
    assert 'id="left-out"' not in response.text
    # What is typed in the form to add notes stays too.
    assert 'name="pasted_text"' not in response.text


def test_putting_a_card_back_twice_changes_nothing(client, web_db):
    (card,) = add_left_out_cards(web_db, 1)
    first_answer = put_back(client, card)

    second_answer = put_back(client, card)

    assert second_answer.text == first_answer.text
    assert "Left out (0)" in second_answer.text
    assert reload(web_db, card.id).set_aside is False


def test_putting_back_forgets_the_other_answer(client, web_db):
    (card,) = add_left_out_cards(web_db, 1)
    card.other_answer = "The new oven made better bread."
    web_db.commit()

    response = put_back(client, card)

    put_back_card = reload(web_db, card.id)
    assert (put_back_card.set_aside, put_back_card.other_answer) == (False, "")
    assert f'id="card-{card.id}"' in response.text
    assert "new oven" not in response.text


def test_putting_back_an_unknown_card_is_404(client):
    assert client.post("/cards/999/put-back").status_code == 404


def test_a_card_that_was_put_back_is_in_the_quiz(client, web_db):
    (card,) = add_left_out_cards(web_db, 1)
    assert "Start today's quiz" not in visible_text(client.get("/").text)

    put_back(client, card)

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
    ],
)
def test_editing_the_texts_also_changes_the_answer(client, web_db, kind, texts, new_answer):
    card = add_example(web_db, kind)
    old_quote = card.source_quote

    response = edit(client, card, texts)

    assert f'id="card-{card.id}"' in response.text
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
