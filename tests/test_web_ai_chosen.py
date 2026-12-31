"""AI-chosen cards on the pages: the mark, the explanation and the link where the quote is, and throwing
them out.
"""

import pytest
from sqlalchemy import select

from quiz.library import reset_source_for_regeneration
from quiz.models import Card
from quiz.question_types.kinds import Kind
from quiz.quiz_days import quiz_day_of
from quiz.web.helpers import utc_now
from tests.factories import make_ai_chosen_card, make_card, make_example_card, make_source, make_topic
from tests.progress_page import visible_text
from tests.quiz_page import QuizPage, start_quiz

MARK = "* AI-chosen"
EXPLANATION = "Tomatoes come from the Americas."
NOT_FROM_YOUR_NOTES = (
    "* AI-chosen. This is not from your notes: the model found it on the internet. It can be wrong."
)
SOURCE = "Source: History of the tomato (example.com)"
ADDRESS = "https://www.example.com/tomatoes"
LINK_START = f'<a href="{ADDRESS}" target="_blank" rel="noopener noreferrer">'
LINK = f"{LINK_START}History of the tomato</a>"


@pytest.fixture
def ai_chosen_card(web_db) -> Card:
    card = make_ai_chosen_card(web_db, make_source(web_db, make_topic(web_db)))
    web_db.commit()
    return card


@pytest.fixture
def card_from_notes(web_db) -> Card:
    card = make_example_card(web_db, Kind.MULTIPLE_CHOICE)
    web_db.commit()
    return card


def topic_page(client, card: Card) -> str:
    return client.get(f"/topics/{card.topic_id}").text


def todays_history(client) -> str:
    return client.get(f"/history/{quiz_day_of(utc_now())}").text


def test_the_question_has_the_mark_after_the_topic(client, ai_chosen_card):
    question = start_quiz(client)

    assert f"Card 1 of 1 · Meditations · {MARK}" in question.text
    assert EXPLANATION not in question.text


def test_the_question_has_no_link_that_could_give_the_answer_away(client, ai_chosen_card):
    question = start_quiz(client)

    assert ADDRESS not in question.html
    assert "History of the tomato" not in question.text


def test_the_answer_has_the_mark_and_the_explanation_instead_of_a_quote(client, ai_chosen_card):
    answer = start_quiz(client).tap("Tomatoes")

    assert f"Meditations · {MARK} {ai_chosen_card.question}" in answer.text
    assert f"Answer Tomatoes {EXPLANATION} {SOURCE} {NOT_FROM_YOUR_NOTES}" in answer.text
    assert LINK in answer.html
    assert "source-quote" not in answer.html
    assert "From your notes on" not in answer.text


def test_the_card_list_has_the_mark(client, ai_chosen_card):
    assert f"Multiple choice · {MARK}" in visible_text(topic_page(client, ai_chosen_card))


def test_the_history_has_the_mark_and_the_explanation_instead_of_a_quote(client, ai_chosen_card):
    start_quiz(client).tap("Tomatoes")

    page = todays_history(client)

    assert f"Meditations · {MARK} {ai_chosen_card.question}" in visible_text(page)
    assert "<summary>Right answer</summary>" in page
    assert f"Answer Tomatoes {EXPLANATION} {SOURCE} {NOT_FROM_YOUR_NOTES}" in visible_text(page)
    assert LINK in page
    assert "source-quote" not in page


def test_without_a_title_the_host_name_is_the_link(client, web_db, ai_chosen_card):
    ai_chosen_card.web_title = ""
    web_db.commit()

    answer = start_quiz(client).tap("Tomatoes")

    assert f"{LINK_START}example.com</a>" in answer.html
    assert f"Source: example.com {NOT_FROM_YOUR_NOTES}" in answer.text


def test_html_in_a_title_is_shown_as_text(client, web_db, ai_chosen_card):
    ai_chosen_card.web_title = "<script>alert(1)</script>"
    web_db.commit()

    answer = start_quiz(client).tap("Tomatoes")

    assert f"{LINK_START}&lt;script&gt;alert(1)&lt;/script&gt;</a> (example.com)" in answer.html
    assert "<script>alert" not in answer.html
    assert "<script>alert" not in todays_history(client)


def test_a_card_from_the_notes_shows_nothing_of_it(client, card_from_notes):
    # Only its section: the topic page also has the button for AI-chosen questions and their own section.
    page_of_topic = topic_page(client, card_from_notes)
    start = page_of_topic.index('id="cards-notes"')
    topics = page_of_topic[start : page_of_topic.index("</details>", start)]
    question = start_quiz(client)
    answer = question.tap("Our judgements")
    history = todays_history(client)

    for page in (topics, question.html, answer.html, history):
        assert "AI-chosen" not in page
        assert "ai-chosen" not in page
    assert '<p class="card-meta">Meditations</p>' in answer.html
    assert "From your notes on Meditations" in answer.text
    assert "<summary>Right answer and your notes</summary>" in history


@pytest.mark.parametrize("is_answered", [False, True], ids=["below the question", "below the answer"])
def test_it_can_be_removed_during_the_quiz(client, web_db, ai_chosen_card, is_answered):
    page: QuizPage = start_quiz(client)
    if is_answered:
        page = page.tap("Tomatoes")

    page.tap("Remove card")

    web_db.refresh(ai_chosen_card)
    assert ai_chosen_card.suspended


def test_an_edited_one_keeps_its_mark_explanation_and_link(client, web_db, ai_chosen_card):
    edit = {
        "question": "Which was unknown in ancient Rome?",
        "answer": "Tomatoes",
        "choices": ai_chosen_card.choices,
    }

    row = client.post(f"/cards/{ai_chosen_card.id}", data=edit).text

    assert MARK in visible_text(row)
    web_db.refresh(ai_chosen_card)
    assert ai_chosen_card.question == "Which was unknown in ancient Rome?"
    assert (ai_chosen_card.ai_chosen, ai_chosen_card.explanation) == (True, EXPLANATION)
    assert (ai_chosen_card.web_url, ai_chosen_card.web_title) == (ADDRESS, "History of the tomato")


def test_regenerate_deletes_every_card_of_the_notes_also_a_removed_one(db):
    source = make_source(db, make_topic(db))
    make_ai_chosen_card(db, source, question="Removed?").suspended = True
    make_ai_chosen_card(db, source, question="Still in the quiz?")
    make_card(db, source, question="Removed, from the notes?").suspended = True

    reset_source_for_regeneration(db, source)

    assert db.scalars(select(Card)).all() == []
