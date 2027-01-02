"""The frame of the quiz: home page, session, multiple choice, rating and removing."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from quiz import daily_quiz
from quiz.models import Card, DailyQuiz, NoteSource, Rating, SourceStatus, StudyDay
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import KIND_LABELS
from quiz.quiz_days import quiz_day_of
from quiz.sessions import record_review
from quiz.web import current_question, helpers, quiz_pages
from quiz.web.helpers import TEMPLATES_DIR
from quiz.web.quiz_pages import when_it_comes_back
from quiz.web.routes import quiz as quiz_routes
from tests.factories import make_card, make_example_card, make_source, make_topic
from tests.progress_page import ask_for_update, update_urls, visible_text
from tests.quiz_page import QuizPage, start_quiz


@dataclass
class Clock:
    now: datetime


def add_cards(web_db, *kinds: str) -> list[int]:
    """Put one card of each given kind into the database, in that order, and return their ids."""
    card_ids = [make_example_card(web_db, kind).id for kind in kinds]
    web_db.commit()
    return card_ids


def test_home_shows_the_streak_and_how_many_cards_are_waiting(client, web_db):
    add_cards(web_db, Kind.FREE_TEXT, Kind.FREE_TEXT)

    response = client.get("/")

    assert "day streak" in response.text
    assert "Start today's quiz" in response.text
    assert "2 cards" in response.text


def test_home_without_cards_points_to_the_topics(client):
    response = client.get("/")

    assert "Nothing to review" in response.text
    assert '<a href="/topics">Add notes to a topic</a> to get new cards.' in response.text


def make_cards_for(web_db, title: str, status: str = SourceStatus.GENERATING) -> NoteSource:
    """A topic that cards are being made for."""
    source = make_source(web_db, make_topic(web_db, title=title), status=status)
    web_db.commit()
    return source


@pytest.mark.parametrize("status", [SourceStatus.PENDING, SourceStatus.GENERATING])
def test_home_says_that_cards_are_being_made(client, web_db, status):
    source = make_cards_for(web_db, "Meditations", status)

    page = client.get("/").text

    assert "Making cards from Meditations…" in visible_text(page).replace(" …", "…")
    assert f'<a href="/topics/{source.topic_id}">Meditations</a>' in page
    assert '<span class="spinner" aria-hidden="true"></span>' in page
    assert 'aria-live="polite"' in page
    assert 'hx-trigger="every 5s"' in page
    assert "Nothing to review" not in page
    assert "Add notes to a topic" not in page


@pytest.mark.parametrize(
    ("titles", "line"),
    [
        (["Meditations", "Enchiridion"], "Making cards from Meditations and Enchiridion…"),
        (["Meditations", "Enchiridion", "Ethics"], "Making cards from Meditations, Enchiridion and Ethics…"),
    ],
)
def test_home_names_every_topic_that_cards_are_being_made_for(client, web_db, titles, line):
    for title in titles:
        make_cards_for(web_db, title)

    page = client.get("/").text

    text = visible_text(page).replace(" ,", ",").replace(" …", "…")
    assert line in text


def test_home_without_notes_in_the_making_has_no_such_line(client, web_db):
    add_cards(web_db, Kind.FREE_TEXT)

    page = client.get("/").text

    assert "Making cards" not in page
    assert "spinner" not in page
    assert update_urls(page) == []


def test_home_says_nothing_about_a_search_for_ai_chosen_questions(client, web_db):
    topic = make_topic(web_db, title="Meditations")
    make_source(web_db, topic, text="", ai_chosen=True, status=SourceStatus.GENERATING)
    web_db.commit()

    page = client.get("/").text

    assert "Making cards" not in page
    assert "spinner" not in page
    assert update_urls(page) == []
    assert "Nothing to review" in page


def test_home_names_only_the_topic_with_notes_in_progress_during_a_search(client, web_db):
    searched = make_topic(web_db, title="Meditations")
    make_source(web_db, searched, text="", ai_chosen=True, status=SourceStatus.GENERATING)
    make_cards_for(web_db, "Enchiridion")

    page = client.get("/").text

    assert "Making cards from Enchiridion…" in visible_text(page).replace(" …", "…")
    assert "Meditations" not in page


def test_the_line_is_under_the_quiz_button(client, web_db):
    add_cards(web_db, Kind.FREE_TEXT)
    make_cards_for(web_db, "Enchiridion")

    page = client.get("/").text

    assert page.index("Start today's quiz") < page.index("Making cards from")


def test_an_update_of_home_that_changes_nothing_is_left_out(client, web_db):
    make_cards_for(web_db, "Meditations")

    assert ask_for_update(client, client.get("/").text).status_code == 204


def test_home_counts_the_cards_as_they_come(client, web_db):
    source = make_cards_for(web_db, "Meditations")
    page = client.get("/").text
    make_card(web_db, source)
    web_db.commit()

    update = ask_for_update(client, page)

    assert '<div id="today-quiz" hx-swap-oob="true">' in update.text
    assert "Start today's quiz · 1 card" in visible_text(update.text)
    assert "Making cards from" in update.text
    assert "spinner" not in update.text
    assert ask_for_update(client, page, update.text).status_code == 204


def test_a_topic_that_is_done_leaves_the_line_on_home(client, web_db):
    done = make_cards_for(web_db, "Meditations")
    make_cards_for(web_db, "Enchiridion")
    page = client.get("/").text
    done.status = SourceStatus.DONE
    web_db.commit()

    update = ask_for_update(client, page).text

    assert "Making cards from Enchiridion" in visible_text(update)
    assert "Meditations" not in update


def test_home_follows_the_number_of_cards_for_the_quiz(client, web_db):
    """Also when nothing changes about the cards being made: here a card is removed elsewhere."""
    card_id, _ = add_cards(web_db, Kind.FREE_TEXT, Kind.FREE_TEXT)
    make_cards_for(web_db, "Enchiridion")
    page = client.get("/").text
    client.post(f"/cards/{card_id}/remove")

    update = ask_for_update(client, page).text

    assert "Start today's quiz · 1 card" in visible_text(update)


def test_when_the_cards_are_made_the_line_on_home_goes(client, web_db):
    source = make_cards_for(web_db, "Meditations")
    page = client.get("/").text
    make_card(web_db, source)
    make_card(web_db, source)
    source.status = SourceStatus.DONE
    web_db.commit()

    update = ask_for_update(client, page).text

    assert '<p id="making-line" hx-swap-oob="delete">' in update
    assert "Start today's quiz · 2 cards" in visible_text(update)
    assert "Making cards" not in update
    assert update_urls(update) == []


def test_home_points_to_the_topics_again_when_no_cards_came_of_it(client, web_db):
    source = make_cards_for(web_db, "Meditations")
    page = client.get("/").text
    source.status = SourceStatus.FAILED
    web_db.commit()

    update = ask_for_update(client, page).text

    assert "Nothing to review" in update
    assert "Add notes to a topic" in update


def finish_between_the_readings_of_home(monkeypatch, web_db, source: NoteSource) -> None:
    """The notes are done, with a card, between the two things Today reads: its topics and its quiz button."""

    def finish() -> None:
        if source.status != SourceStatus.DONE:
            make_card(web_db, source)
            source.status = SourceStatus.DONE
            web_db.commit()

    def then_finish(read: Callable) -> Callable:
        def read_then_finish(db: Session):
            result = read(db)
            finish()
            return result

        return read_then_finish

    for name in ["topics_in_progress", "quiz_button_context"]:
        monkeypatch.setattr(quiz_routes, name, then_finish(getattr(quiz_routes, name)))


def test_home_is_not_left_behind_when_cards_are_done_while_it_is_read(client, web_db, monkeypatch):
    source = make_cards_for(web_db, "Meditations")
    finish_between_the_readings_of_home(monkeypatch, web_db, source)

    page = client.get("/").text

    assert "Start today's quiz · 1 card" in visible_text(page)
    assert '<p id="making-line" hx-swap-oob="delete">' in ask_for_update(client, page).text


def test_an_update_of_home_is_not_left_behind_either(client, web_db, monkeypatch):
    source = make_cards_for(web_db, "Meditations")
    page = client.get("/").text
    finish_between_the_readings_of_home(monkeypatch, web_db, source)

    update = ask_for_update(client, page).text

    assert "Start today's quiz · 1 card" in visible_text(update)


def test_the_quiz_says_nothing_about_cards_being_made(client, web_db):
    add_cards(web_db, Kind.FREE_TEXT)
    make_cards_for(web_db, "Enchiridion")

    page = start_quiz(client)

    assert "Making cards" not in page.text
    assert "spinner" not in page.html


def test_quiz_without_a_started_session_goes_home(client):
    response = client.get("/quiz", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_an_answer_without_a_started_session_goes_home(client, web_db, saved_reviews):
    (card_id,) = add_cards(web_db, Kind.FREE_TEXT)

    response = client.post("/quiz/rate", data={"card_id": card_id, "rating": Rating.GOOD})

    assert response.headers["HX-Redirect"] == "/"
    assert saved_reviews() == []


def test_session_ends_after_its_cards_even_when_one_is_due_again(client, web_db, saved_reviews):
    """A card rated "Not at all" is not asked again within the same session."""
    add_cards(web_db, Kind.FREE_TEXT, Kind.FREE_TEXT)

    page = start_quiz(client)
    assert "Card 1 of 2" in page.text
    page = page.tap("I don't know").rate("Not at all")
    assert "Card 2 of 2" in page.text
    page = page.tap("I don't know").rate("Well")

    assert "Today's quiz is done." in page.text
    assert len(saved_reviews()) == 2
    assert web_db.scalars(select(StudyDay)).one().cards_reviewed == 2
    assert "Today's quiz is done." in client.get("/quiz").text


def test_rating_must_be_one_to_four(client, web_db, saved_reviews):
    (card_id,) = add_cards(web_db, Kind.FREE_TEXT)
    client.post("/quiz/start")

    response = client.post("/quiz/rate", data={"card_id": card_id, "rating": 7})

    assert response.status_code == 422
    assert saved_reviews() == []


def test_multiple_choice_right_answer_is_rated_good(client, web_db, saved_reviews):
    add_cards(web_db, Kind.MULTIPLE_CHOICE)

    page = start_quiz(client).tap("Our judgements")

    assert "✓ Right!" in page.text
    assert "This card comes back in 2 days." in page.text
    assert "our disturbance comes only from our own judgements" in page.text
    assert [review.rating for review in saved_reviews()] == [Rating.GOOD]
    assert "Today's quiz is done." in page.tap("Next").text


def test_multiple_choice_wrong_answer_is_rated_again(client, web_db, saved_reviews):
    add_cards(web_db, Kind.MULTIPLE_CHOICE)

    page = start_quiz(client).tap("Bad luck")

    assert "✗ Not quite. You chose: Bad luck" in page.text
    assert "This card comes back tomorrow." in page.text
    assert "Answer Our judgements" in page.text
    (review,) = saved_reviews()
    assert (review.rating, review.answer_text) == (Rating.AGAIN, "Bad luck")


def test_a_choice_that_is_not_on_the_card_is_refused(client, web_db, saved_reviews):
    (card_id,) = add_cards(web_db, Kind.MULTIPLE_CHOICE)
    client.post("/quiz/start")

    response = client.post("/quiz/choose", data={"card_id": card_id, "choice": "Fate"})

    assert response.status_code == 422
    assert saved_reviews() == []


def test_a_choice_on_a_card_without_choices_is_refused(client, web_db, saved_reviews):
    card = make_example_card(web_db, Kind.MULTIPLE_CHOICE)
    card.choices = None
    web_db.commit()
    # Without following the redirect: the question page of such a card can't be shown.
    client.post("/quiz/start", follow_redirects=False)

    response = client.post("/quiz/choose", data={"card_id": card.id, "choice": "Fate"})

    assert response.status_code == 422
    assert response.json()["detail"] == "This is not one of the choices."
    assert saved_reviews() == []


def test_a_double_tap_saves_one_review(client, web_db, saved_reviews):
    first_id, _second_id = add_cards(web_db, Kind.MULTIPLE_CHOICE, Kind.MULTIPLE_CHOICE)
    page = start_quiz(client)

    page.tap("Our judgements")
    second_response = page.tap("Our judgements")

    assert "Card 2 of 2" in second_response.text
    assert [review.card_id for review in saved_reviews()] == [first_id]


@pytest.mark.parametrize(
    ("kind", "url", "fields"),
    [
        (Kind.FREE_TEXT, "/quiz/choose", {"choice": "Our judgements"}),
        (Kind.FREE_TEXT, "/quiz/check", {"placements": [0, 1, 2]}),
        (Kind.FREE_TEXT, "/quiz/place", {"placements": [-1, -1, -1], "move": "0:0"}),
        (Kind.FREE_TEXT, "/quiz/spot", {"word": 0}),
        (Kind.FREE_TEXT, "/quiz/guess", {"clues_shown": 1, "guess": "Zeno"}),
        (Kind.FREE_TEXT, "/quiz/next-clue", {"clues_shown": 1}),
        (Kind.FREE_TEXT, "/quiz/argue", {"argument": "Because"}),
        (Kind.FREE_TEXT, "/quiz/reply", {"argument": "a", "objection": "b", "reply": "c"}),
        (Kind.WHO_AM_I, "/quiz/grade", {"answer_text": "Zeno"}),
        (Kind.ORDER_EVENTS, "/quiz/dont-know", {}),
        (Kind.ORDER_EVENTS, "/quiz/rate", {"rating": Rating.GOOD}),
        (Kind.MULTIPLE_CHOICE, "/quiz/rate", {"rating": Rating.GOOD}),
    ],
)
def test_a_question_can_only_be_answered_with_its_own_form(
    client, web_db, saved_reviews, fake_provider, kind, url, fields
):
    (card_id,) = add_cards(web_db, kind)
    client.post("/quiz/start")

    response = client.post(url, data={"card_id": card_id, **fields})

    assert response.status_code == 422
    assert saved_reviews() == []
    assert fake_provider.calls == []


@pytest.mark.parametrize("kind", KIND_LABELS)
def test_every_type_can_be_asked(client, web_db, kind):
    add_cards(web_db, kind)

    page = start_quiz(client)

    assert "Card 1 of 1" in page.text
    assert "Edit card" in page.labels
    assert (TEMPLATES_DIR / "answers" / f"{kind}.html").exists()


def test_removing_a_card_during_the_quiz_moves_on(client, web_db, saved_reviews):
    first_id, _second_id = add_cards(web_db, Kind.FREE_TEXT, Kind.FREE_TEXT)

    page = start_quiz(client).tap("Remove card")

    assert "Card 2 of 2" in page.text
    web_db.expire_all()
    assert web_db.get(Card, first_id).suspended is True
    assert saved_reviews() == []


def test_cards_removed_elsewhere_are_skipped(client, web_db):
    first_id, second_id = add_cards(web_db, Kind.FREE_TEXT, Kind.FREE_TEXT)
    client.post("/quiz/start")
    web_db.get(Card, first_id).suspended = True
    web_db.commit()

    page = client.get("/quiz")

    assert f'name="card_id" value="{second_id}"' in page.text


def test_an_answer_to_a_card_removed_elsewhere_is_ignored(client, web_db, saved_reviews):
    first_id, _second_id = add_cards(web_db, Kind.MULTIPLE_CHOICE, Kind.MULTIPLE_CHOICE)
    page = start_quiz(client)
    web_db.get(Card, first_id).suspended = True
    web_db.commit()

    page = page.tap("Our judgements")

    assert "Card 2 of 2" in page.text
    assert saved_reviews() == []


# Every route that answers a card, with fields it would accept.
ANSWERS_ABOUT_A_CARD = [
    ("/quiz/choose", {"choice": "Our judgements"}),
    ("/quiz/rate", {"rating": Rating.GOOD}),
    ("/quiz/place", {"placements": [-1, -1, -1], "move": "0:0"}),
    ("/quiz/check", {"placements": [0, 1, 2]}),
    ("/quiz/spot", {"word": 0}),
    ("/quiz/grade", {"answer_text": "My own words"}),
    ("/quiz/guess", {"clues_shown": 1, "guess": "Nineveh"}),
    ("/quiz/next-clue", {"clues_shown": 1}),
    ("/quiz/argue", {"argument": "My case"}),
    ("/quiz/reply", {"argument": "My case", "objection": "But why?", "reply": "Because."}),
    ("/quiz/dont-know", {}),
]


@pytest.mark.parametrize(("url", "fields"), ANSWERS_ABOUT_A_CARD)
def test_an_answer_about_another_card_shows_the_current_card_and_saves_nothing(
    client, web_db, saved_reviews, fake_provider, url, fields
):
    current_id, other_id = add_cards(web_db, Kind.FREE_TEXT, Kind.FREE_TEXT)
    client.post("/quiz/start")

    page = QuizPage(client, client.post(url, data={"card_id": other_id, **fields}))

    assert "Card 1 of 2" in page.text
    assert f'name="card_id" value="{current_id}"' in page.html
    assert saved_reviews() == []
    assert fake_provider.calls == []


def test_an_ignored_answer_still_counts_the_quiz_it_finishes(client, web_db):
    _first_id, second_id = add_cards(web_db, Kind.MULTIPLE_CHOICE, Kind.MULTIPLE_CHOICE)
    page = start_quiz(client).tap("Our judgements").tap("Next")
    web_db.get(Card, second_id).suspended = True
    web_db.commit()

    page = page.tap("Our judgements")

    assert "Today's quiz is done." in page.text
    assert web_db.scalars(select(StudyDay)).one().cards_reviewed == 1


def test_an_error_after_saving_an_answer_undoes_it(client, web_db, saved_reviews, monkeypatch):
    add_cards(web_db, Kind.MULTIPLE_CHOICE)
    page = start_quiz(client)

    def fail_to_render(*args):
        raise RuntimeError("The page can't be shown.")

    monkeypatch.setattr(quiz_routes, "render_saved_answer", fail_to_render)
    with pytest.raises(RuntimeError):
        page.tap("Our judgements")

    assert saved_reviews() == []
    assert web_db.scalars(select(StudyDay)).all() == []


def test_an_error_after_saving_also_undoes_the_progress_of_the_quiz(
    client, web_db, saved_reviews, monkeypatch
):
    add_cards(web_db, Kind.MULTIPLE_CHOICE, Kind.MULTIPLE_CHOICE)
    page = start_quiz(client)

    def fail_to_render(*args):
        raise RuntimeError("The page can't be shown.")

    monkeypatch.setattr(quiz_routes, "render_saved_answer", fail_to_render)
    with pytest.raises(RuntimeError):
        page.tap("Our judgements")

    assert saved_reviews() == []
    assert "Continue the quiz (1 of 2)" in client.get("/").text


def test_when_saving_fails_the_user_gets_an_error_and_not_saved(web_app, web_db, saved_reviews):
    (card_id,) = add_cards(web_db, Kind.MULTIPLE_CHOICE)
    # The error is answered like a real server does, instead of being raised in the test.
    client = TestClient(web_app, raise_server_exceptions=False)
    start_quiz(client)

    def fail_to_save(connection):
        raise OperationalError("COMMIT", {}, Exception("database is locked"))

    # The database refuses, so the test does not depend on how the app calls its session.
    event.listen(web_app.state.session_factory.kw["bind"], "commit", fail_to_save)
    response = client.post("/quiz/choose", data={"card_id": card_id, "choice": "Our judgements"})

    assert response.status_code == 500
    assert "This card comes back" not in response.text
    assert saved_reviews() == []
    assert web_db.scalars(select(DailyQuiz)).one().cards_done == 0


def test_home_offers_to_continue_a_started_quiz(client, web_db):
    add_cards(web_db, Kind.FREE_TEXT, Kind.FREE_TEXT)
    start_quiz(client).tap("I don't know").rate("Well")

    assert "Continue the quiz (2 of 2)" in client.get("/").text


# --- After today's quiz ----------------------------------------------------------------------------


def finish_a_quiz_of_one_card(client, web_db) -> QuizPage:
    """Returns the page at the end of the quiz."""
    add_cards(web_db, Kind.MULTIPLE_CHOICE)
    return start_quiz(client).tap("Our judgements").tap("Next")


def home_page(client) -> QuizPage:
    return QuizPage(client, client.get("/"))


@pytest.mark.parametrize(("cards_left", "label"), [(1, "Do 1 more card"), (12, "Do 10 more cards")])
def test_after_the_quiz_home_offers_more_cards(client, web_db, cards_left, label):
    finish_a_quiz_of_one_card(client, web_db)
    add_cards(web_db, *[Kind.FREE_TEXT] * cards_left)

    page = home_page(client)

    assert "Today's quiz is done." in page.text
    assert page.labels == [label]
    assert page.find_button(label).attributes["class"] == "button"
    assert "Start today's quiz" not in page.text
    assert "nothing more" not in page.text


def test_after_the_quiz_home_says_when_there_is_nothing_more(client, web_db):
    finish_a_quiz_of_one_card(client, web_db)

    page = home_page(client)

    assert "Today's quiz is done. There is nothing more to ask today." in page.text
    assert page.labels == []
    assert "Nothing to review" not in page.text
    assert "Add notes to a topic" not in page.text


def test_an_extra_round_is_continued(client, web_db):
    finish_a_quiz_of_one_card(client, web_db)
    add_cards(web_db, Kind.FREE_TEXT)

    page = home_page(client).tap("Do 1 more card")

    assert "Card 1 of 1" in page.text
    assert "Continue the quiz (1 of 1)" in home_page(client).text


def test_home_after_the_quiz_offers_the_cards_that_are_being_made(client, web_db):
    finish_a_quiz_of_one_card(client, web_db)
    source = make_cards_for(web_db, "Enchiridion")
    page = client.get("/").text
    assert "Today's quiz is done." in visible_text(page)
    assert "nothing more" not in page

    make_card(web_db, source)
    web_db.commit()
    update = ask_for_update(client, page).text

    assert "Today's quiz is done. Do 1 more card" in visible_text(update)
    assert "nothing more" not in update


def test_home_after_the_quiz_says_nothing_more_when_no_cards_came_of_it(client, web_db):
    finish_a_quiz_of_one_card(client, web_db)
    source = make_cards_for(web_db, "Enchiridion")
    page = client.get("/").text
    source.status = SourceStatus.FAILED
    web_db.commit()

    update = ask_for_update(client, page).text

    assert "Today's quiz is done. There is nothing more to ask today." in visible_text(update)
    assert "Do " not in visible_text(update)


def test_the_end_of_the_quiz_offers_more_cards(client, web_db):
    add_cards(web_db, Kind.MULTIPLE_CHOICE, Kind.MULTIPLE_CHOICE)
    one_a_day = {"questions_per_day": "1", "kinds": [Kind.MULTIPLE_CHOICE], "color_scheme": "violet"}
    client.post("/settings", data=one_a_day)

    page = start_quiz(client).tap("Our judgements").tap("Next")

    assert "Today's quiz is done." in page.text
    assert page.labels == ["Do 1 more card"]
    assert page.find_button("Do 1 more card").attributes["class"] == "button"
    assert "Card 1 of 1" in page.tap("Do 1 more card").text


def test_the_end_of_the_quiz_says_when_there_is_nothing_more(client, web_db):
    page = finish_a_quiz_of_one_card(client, web_db)

    assert "There is nothing more to ask today." in page.text
    assert page.labels == []


def test_the_end_of_the_quiz_does_not_say_nothing_more_while_cards_are_made(client, web_db):
    make_cards_for(web_db, "Enchiridion")

    page = finish_a_quiz_of_one_card(client, web_db)

    assert "Today's quiz is done." in page.text
    assert "nothing more" not in page.text


# --- Two devices, one quiz -------------------------------------------------------------------------


@pytest.fixture
def phone(web_app) -> TestClient:
    return TestClient(web_app)


@pytest.fixture
def mac(web_app) -> TestClient:
    """A second device."""
    return TestClient(web_app)


def test_a_quiz_finished_on_the_mac_is_not_asked_again_on_the_phone(phone, mac, web_db, saved_reviews):
    add_cards(web_db, Kind.MULTIPLE_CHOICE, Kind.MULTIPLE_CHOICE)
    phone_page = start_quiz(phone)
    mac_page = start_quiz(mac)
    mac_page.tap("Our judgements").tap("Next").tap("Our judgements")

    phone_page = phone_page.tap("Bad luck")

    assert "Today's quiz is done." in phone_page.text
    assert "Today's quiz is done." in phone.get("/quiz").text
    assert [review.rating for review in saved_reviews()] == [Rating.GOOD, Rating.GOOD]


def test_the_phone_goes_on_where_the_mac_stopped(phone, mac, web_db, saved_reviews):
    first_id, second_id, third_id = add_cards(web_db, *[Kind.MULTIPLE_CHOICE] * 3)
    start_quiz(phone).tap("Our judgements")
    start_quiz(mac).tap("Our judgements")

    phone_page = QuizPage(phone, phone.get("/quiz"))
    assert "Card 3 of 3" in phone_page.text
    phone_page.tap("Our judgements")

    assert [review.card_id for review in saved_reviews()] == [first_id, second_id, third_id]


def test_the_mac_shows_how_far_the_phone_is(phone, mac, web_db):
    add_cards(web_db, *[Kind.MULTIPLE_CHOICE] * 3)
    start_quiz(phone).tap("Our judgements")

    assert "Continue the quiz (2 of 3)" in mac.get("/").text


def test_an_old_home_page_that_still_says_start_goes_on_with_the_quiz(phone, mac, web_db):
    add_cards(web_db, *[Kind.MULTIPLE_CHOICE] * 3)
    assert "Start today's quiz" in mac.get("/").text
    start_quiz(phone).tap("Our judgements")

    mac_page = start_quiz(mac)

    assert "Card 2 of 3" in mac_page.text


def test_two_devices_that_start_at_the_same_moment_get_one_quiz(phone, mac, web_db, monkeypatch):
    add_cards(web_db, Kind.MULTIPLE_CHOICE, Kind.MULTIPLE_CHOICE)
    choose_card_ids = daily_quiz.choose_card_ids
    mac_pages = []

    def choose_after_the_mac_has_started(db, now):
        """The phone has seen that there is no quiz yet. Before it saves one, the Mac does."""
        monkeypatch.setattr(daily_quiz, "choose_card_ids", choose_card_ids)
        mac_pages.append(start_quiz(mac))
        return choose_card_ids(db, now)

    monkeypatch.setattr(daily_quiz, "choose_card_ids", choose_after_the_mac_has_started)
    phone_page = start_quiz(phone)

    assert "Card 1 of 2" in phone_page.text
    assert "Card 1 of 2" in mac_pages[0].text
    assert len(web_db.scalars(select(DailyQuiz)).all()) == 1


def test_a_second_quiz_is_for_all_devices(phone, mac, web_db):
    add_cards(web_db, Kind.MULTIPLE_CHOICE)
    start_quiz(phone).tap("Our judgements")
    (new_id,) = add_cards(web_db, Kind.MULTIPLE_CHOICE)

    assert "Card 1 of 1" in start_quiz(mac).text

    assert "Continue the quiz (1 of 1)" in phone.get("/").text
    assert f'name="card_id" value="{new_id}"' in phone.get("/quiz").text


def test_a_change_of_settings_leaves_the_started_quiz_as_it_is_on_every_device(phone, mac, web_db):
    add_cards(web_db, *[Kind.FREE_TEXT] * 5)
    start_quiz(phone)

    mac.post(
        "/settings",
        data={"questions_per_day": "2", "kinds": [Kind.MULTIPLE_CHOICE], "color_scheme": "violet"},
    )

    assert "Card 1 of 5" in start_quiz(mac).text


def test_a_puzzle_half_done_on_the_phone_starts_again_on_the_mac(phone, mac, web_db):
    add_cards(web_db, Kind.ORDER_EVENTS)
    untouched_question = start_quiz(phone)
    half_done = untouched_question.tap("Nineveh is destroyed")

    mac_page = QuizPage(mac, mac.get("/quiz"))

    assert half_done.html != untouched_question.html
    assert mac_page.labels == untouched_question.labels
    assert mac_page.form_data(mac_page.find_button("Nineveh is destroyed")) == untouched_question.form_data(
        untouched_question.find_button("Nineveh is destroyed")
    )


@pytest.fixture
def clock(monkeypatch) -> Clock:
    """Midday, so that waiting a few minutes never makes it the next day."""
    clock = Clock(now=datetime(2026, 12, 23, 12, 0).astimezone(UTC))
    for module in (helpers, current_question, quiz_routes, quiz_pages):
        monkeypatch.setattr(module, "utc_now", lambda: clock.now)
    return clock


def test_a_quiz_finished_after_midnight_counts_for_the_evening_it_began(client, web_db, saved_reviews, clock):
    card_ids = add_cards(web_db, *[Kind.MULTIPLE_CHOICE] * 2)
    clock.now = datetime(2026, 12, 23, 23, 50).astimezone()
    page = start_quiz(client).tap("Our judgements").tap("Next")

    clock.now = datetime(2026, 12, 24, 0, 10).astimezone()
    page = page.tap("Our judgements").tap("Next")

    assert "Today's quiz is done." in page.text
    assert [review.card_id for review in saved_reviews()] == card_ids
    study_day = web_db.scalars(select(StudyDay)).one()
    assert (study_day.day, study_day.cards_reviewed) == (date(2026, 12, 23), 2)


def test_a_quiz_left_open_until_four_in_the_morning_is_over(client, web_db, clock):
    add_cards(web_db, *[Kind.MULTIPLE_CHOICE] * 2)
    clock.now = datetime(2026, 12, 23, 23, 50).astimezone()
    start_quiz(client)

    clock.now = datetime(2026, 12, 24, 3, 59).astimezone()
    assert "Continue the quiz" in client.get("/").text
    clock.now = datetime(2026, 12, 24, 4, 0).astimezone()
    assert "Start today's quiz" in client.get("/").text


def test_a_typed_question_rated_on_the_mac_can_not_be_rated_on_the_phone(
    phone, mac, web_db, saved_reviews, fake_provider
):
    add_cards(web_db, Kind.FREE_TEXT, Kind.MULTIPLE_CHOICE)
    phone_question = start_quiz(phone)
    phone_answer = phone_question.tap("I don't know")
    start_quiz(mac).tap("I don't know").rate("Well")

    assert "Card 2 of 2" in phone_answer.rate("Not at all").text
    assert "Card 2 of 2" in phone_question.tap("Check my answer", answer_text="Too late").text

    assert [review.rating for review in saved_reviews()] == [Rating.GOOD]
    assert fake_provider.calls == []


def test_a_second_quiz_does_not_ask_a_card_answered_today(client, web_db, saved_reviews):
    (card_id,) = add_cards(web_db, Kind.MULTIPLE_CHOICE)
    start_quiz(client).tap("Bad luck").tap("Next")
    # As after an answer under the old schedule, which had a card back within minutes.
    web_db.expire_all()
    web_db.get(Card, card_id).due = datetime.now(UTC)
    web_db.commit()

    response = client.post("/quiz/start", follow_redirects=False)

    assert response.headers["location"] == "/"
    assert "There is nothing more to ask today." in client.get("/").text
    assert [review.rating for review in saved_reviews()] == [Rating.AGAIN]


# --- When a card comes back -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("days", "words"),
    [
        (1, "tomorrow"),
        (2, "in 2 days"),
        (13, "in 13 days"),
        (14, "in 2 weeks"),
        (17, "in 2 weeks"),
        (18, "in 3 weeks"),
        (59, "in 8 weeks"),
        (60, "in 2 months"),
        (76, "in 2 months"),
        (77, "in 3 months"),
        (729, "in 24 months"),
        (730, "in 2 years"),
        (913, "in 2 years"),
        (914, "in 3 years"),
    ],
)
def test_when_a_card_comes_back_is_said_in_days_weeks_months_or_years(days, words):
    assert when_it_comes_back(days) == words


# --- Rating a typed question ----------------------------------------------------------------------


def test_the_suggested_rating_is_selected_and_next_saves_it(client, web_db, saved_reviews):
    add_cards(web_db, Kind.FREE_TEXT)

    page = start_quiz(client).tap("I don't know")

    # The ratings are a choice, so the only way to go on is "Next".
    assert page.radio_labels == ["Not at all", "Partly", "Well", "Perfectly"]
    assert page.labels == ["Next", "Edit card", "Remove card"]
    assert page.chosen == ["Not at all"]
    assert "How well did you know it?" in page.text
    assert "Suggested: Not at all. Tap another one if you disagree." in page.text

    assert "Today's quiz is done." in page.tap("Next").text
    assert [review.rating for review in saved_reviews()] == [Rating.AGAIN]


@pytest.mark.parametrize("kind", [Kind.FREE_TEXT, Kind.COMPARE_TOPICS, Kind.WHO_AM_I, Kind.DEFEND_VIEW])
def test_every_typed_question_goes_on_the_same_way(client, web_db, saved_reviews, kind):
    make_example_card(web_db, kind)
    web_db.commit()

    page = start_quiz(client).tap("I don't know")

    assert page.radio_labels == ["Not at all", "Partly", "Well", "Perfectly"]
    # The form is always sent, so the server asks for a missing rating in every browser.
    assert not any("required" in radio.attributes for radio in page.radios)
    assert "button-primary button-big" in page.find_button("Next").attributes["class"]
    page.rate("Partly")
    assert [review.rating for review in saved_reviews()] == [Rating.HARD]


def test_not_at_all_means_tomorrow_also_for_a_card_known_for_long(client, web_db, clock):
    (card_id,) = add_cards(web_db, Kind.FREE_TEXT)
    for days_ago in [200, 190, 150]:
        record_review(web_db, card_id, Rating.EASY, "", clock.now - timedelta(days=days_ago))
    web_db.get(Card, card_id).due = clock.now
    web_db.commit()
    page = start_quiz(client).tap("I don't know")

    page.rate("Not at all")

    web_db.expire_all()
    due = web_db.get(Card, card_id).due
    assert quiz_day_of(due) == quiz_day_of(clock.now) + timedelta(days=1)


@pytest.mark.parametrize(
    ("study_days", "tiles"),
    [
        ([], "0 day streak 0 best streak 0 reviewed today"),
        ([date(2026, 12, 22), date(2026, 12, 23)], "2 day streak 2 best streak current 0 reviewed today"),
        ([date(2026, 12, 2), date(2026, 12, 3)], "0 day streak 2 best streak ended 3 Dec 0 reviewed today"),
        ([date(2025, 12, 3)], "0 day streak 1 best streak ended 3 Dec 2025 0 reviewed today"),
    ],
    ids=["none", "current", "over", "another year"],
)
def test_the_best_streak_says_when_it_was(client, web_db, clock, study_days, tiles):
    web_db.add_all(StudyDay(day=day) for day in study_days)
    web_db.commit()

    assert tiles in visible_text(client.get("/").text)
