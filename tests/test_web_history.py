"""The history pages, and the ways to get to them."""

import re
from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from quiz.llm.base import LLMError
from quiz.models import Card, Rating, Review
from quiz.question_types.defend_view import Debate
from quiz.question_types.kinds import Kind
from quiz.quiz_days import noon_of_quiz_day
from quiz.web.helpers import current_quiz_day, day_in_words, short_date
from tests.factories import make_example_card
from tests.progress_page import visible_text
from tests.quiz_page import QuizPage, start_quiz


def add_card(web_db: Session, kind: str = Kind.FREE_TEXT) -> Card:
    card = make_example_card(web_db, kind)
    web_db.commit()
    return card


def add_answer(
    web_db: Session,
    card: Card,
    answer_text: str = "My answer.",
    rating: Rating = Rating.GOOD,
    feedback: str = "",
    days_ago: int = 0,
) -> None:
    reviewed_at = noon_of_quiz_day(current_quiz_day() - timedelta(days=days_ago))
    web_db.add(
        Review(card=card, rating=rating, answer_text=answer_text, feedback=feedback, reviewed_at=reviewed_at)
    )
    web_db.commit()


def todays_page(client) -> str:
    response = client.get(f"/history/{current_quiz_day()}")
    assert response.status_code == 200
    return response.text


def single_spaced(text: str) -> str:
    return " ".join(text.split())


def has_empty_paragraph(page: str) -> bool:
    return re.search(r"<p[^>]*>\s*</p>", page) is not None


# --- The list of days -----------------------------------------------------------------------------


def test_the_tile_links_to_the_history_and_counts_its_answers_of_today(client, web_db):
    card = add_card(web_db)
    for _ in range(3):
        add_answer(web_db, card)

    home = client.get("/").text
    history = client.get("/history").text

    tile = re.search(r'<a class="stat stat-link" href="/history">(.*?)</a>', home, re.DOTALL).group(1)
    assert visible_text(tile) == "3 reviewed today"
    assert "Today 3 answers · Meditations" in visible_text(history)


def test_the_tile_is_a_link_also_at_zero(client):
    assert '<a class="stat stat-link" href="/history">' in client.get("/").text


def test_the_list_names_each_day_with_its_answers_and_topics(client, web_db):
    meditations = add_card(web_db)
    comparison = add_card(web_db, Kind.COMPARE_TOPICS)
    add_answer(web_db, meditations, days_ago=1)
    add_answer(web_db, comparison, days_ago=1)
    add_answer(web_db, meditations)

    page = client.get("/history").text

    assert "<h1>History</h1>" in page
    assert "<title>History &middot; Daily Recall</title>" in page
    # A comparison counts for the topic of its card.
    assert "Today 1 answer · Meditations Yesterday 2 answers · Meditations" in visible_text(page)
    assert f'href="/history/{current_quiz_day()}"' in page
    assert f'href="/history/{current_quiz_day() - timedelta(days=1)}"' in page
    assert "Older days" not in page
    assert "Newest days" not in page


def test_older_days_are_on_the_next_page(client, web_db):
    card = add_card(web_db)
    add_answer(web_db, card)
    add_answer(web_db, card, days_ago=40)
    older_day = current_quiz_day() - timedelta(days=40)

    newest_page = client.get("/history").text
    assert f'href="/history?until={older_day}"' in newest_page
    assert f'href="/history/{older_day}"' not in newest_page

    older_page = client.get(f"/history?until={older_day}").text
    assert f'href="/history/{older_day}"' in older_page
    assert '<a href="/history">Newest days</a>' in older_page
    assert "Older days" not in older_page


def test_without_any_answer_the_history_says_so(client):
    page = client.get("/history").text

    assert "No answers yet. After your first quiz you will find them here." in page


def test_a_page_before_the_first_answer_does_not_say_there_are_none_at_all(client, web_db):
    add_answer(web_db, add_card(web_db))

    page = client.get("/history?until=2000-01-01").text

    assert "No older days." in page
    assert "No answers yet" not in page
    assert '<a href="/history">Newest days</a>' in page


# --- The page of a day ----------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(Kind))
def test_every_type_shows_the_question_my_answer_the_rating_and_the_right_answer(client, web_db, kind):
    card = add_card(web_db, kind)
    add_answer(web_db, card, "What I said.")

    page = todays_page(client)

    text = visible_text(page)
    assert single_spaced(card.question) in text
    assert "Your answer What I said. How well you knew it: Well" in text
    assert f"Right answer and your notes Answer {single_spaced(card.answer)}" in text
    assert single_spaced(card.source_quote) in text
    assert "From your notes on Meditations" in text
    # Folded, so that a day can be scrolled.
    assert "<summary>Right answer and your notes</summary>" in page
    assert "<details open" not in page


def test_the_day_page_has_its_day_as_title_and_a_way_back(client, web_db):
    add_answer(web_db, add_card(web_db))

    page = todays_page(client)

    assert "<title>Today &middot; Daily Recall</title>" in page
    assert "<h1>Today</h1>" in page
    assert '<a href="/history">All days</a>' in page


def test_the_answers_are_in_the_order_given(client, web_db):
    card = add_card(web_db)
    add_answer(web_db, card, "First try.")
    add_answer(web_db, card, "Second try.")

    page = todays_page(client)

    assert page.count('class="panel"') == 2
    assert page.index("First try.") < page.index("Second try.")


@pytest.mark.parametrize(
    ("rating", "name", "color"),
    [
        (Rating.AGAIN, "Not at all", "verdict-wrong"),
        (Rating.HARD, "Partly", "verdict-partial"),
        (Rating.GOOD, "Well", "verdict-correct"),
        (Rating.EASY, "Perfectly", "verdict-correct"),
    ],
)
def test_the_rating_says_what_it_is_and_has_the_colour_of_a_verdict(client, web_db, rating, name, color):
    add_answer(web_db, add_card(web_db), rating=rating)

    assert f'How well you knew it: <span class="verdict {color}">{name}</span>' in todays_page(client)


def test_a_comparison_shows_both_topics_and_both_quotes(client, web_db):
    add_answer(web_db, add_card(web_db, Kind.COMPARE_TOPICS))

    text = visible_text(todays_page(client))

    assert "Meditations and The Republic" in text
    assert "our disturbance comes only from our own judgements From your notes on Meditations" in text
    assert "the just man is happy even on the rack From your notes on The Republic" in text


def shown_without_unfolding(page: str) -> str:
    return visible_text(page.split("<details")[0])


def test_who_am_i_shows_all_its_clues_with_the_question(client, web_db):
    add_answer(web_db, add_card(web_db, Kind.WHO_AM_I), "Seneca")

    page = todays_page(client)

    assert (
        "Who or what am I? I wrote only for myself. I ruled an empire. "
        "I was a Stoic on the throne of Rome. Your answer Seneca"
    ) in shown_without_unfolding(page)
    assert '<ol class="clues">' in page


def test_spot_the_mistake_shows_the_passage_as_it_was_asked(client, web_db):
    add_answer(web_db, add_card(web_db, Kind.SPOT_MISTAKE), "body")

    shown = shown_without_unfolding(todays_page(client))

    assert "Things themselves do not touch our body in any way. Your answer body" in shown
    assert "the soul" not in shown


def test_a_debate_shows_case_objection_and_reply(client, web_db):
    debate = Debate("Harm is a judgement.", "And a broken leg?", "The leg is not you.")
    add_answer(web_db, add_card(web_db, Kind.DEFEND_VIEW), debate.as_text())

    page = todays_page(client)

    assert (
        '<p class="multiline">My case: Harm is a judgement.\n\nObjection: And a broken leg?\n\n'
        "My reply: The leg is not you.</p>"
    ) in page


def test_an_answer_of_several_lines_keeps_them(client, web_db):
    add_answer(web_db, add_card(web_db, Kind.ORDER_EVENTS), "1. First\n2. Second")

    assert '<p class="multiline">1. First\n2. Second</p>' in todays_page(client)


def test_the_feedback_given_in_the_quiz_is_on_the_page_of_the_day(client, web_db, fake_provider):
    add_card(web_db)
    fake_provider.queue({"verdict": "partial", "feedback": "You named judgements, not their source."})
    start_quiz(client).tap("Check my answer", answer_text="Judgements").rate("Partly")

    text = visible_text(todays_page(client))

    assert (
        "Your answer Judgements Feedback You named judgements, not their source. How well you knew it: Partly"
    ) in text


@pytest.mark.parametrize("answer_text", ["Judgements", ""])
def test_without_feedback_there_is_no_empty_line(client, web_db, answer_text):
    add_answer(web_db, add_card(web_db), answer_text)

    page = todays_page(client)

    assert not has_empty_paragraph(page)
    assert "Feedback" not in page


@pytest.mark.parametrize("answer_text", ["", "  \n "])
def test_an_empty_answer_says_that_none_was_given(client, web_db, answer_text):
    add_answer(web_db, add_card(web_db), answer_text, rating=Rating.AGAIN)

    page = todays_page(client)

    assert "You gave no answer." in page
    assert "Your answer" not in page


def test_an_empty_answer_with_feedback_shows_only_the_feedback(client, web_db):
    add_answer(web_db, add_card(web_db), "", feedback="You did not write an answer.")

    page = todays_page(client)

    assert "You did not write an answer." in page
    assert "You gave no answer." not in page
    assert "Your answer" not in page


def test_i_dont_know_in_the_quiz_shows_that_no_answer_was_given(client, web_db):
    add_card(web_db)
    start_quiz(client).tap("I don't know", answer_text="").rate("Not at all")

    assert "You gave no answer." in todays_page(client)


def test_html_in_an_answer_or_in_the_feedback_is_shown_as_text(client, web_db):
    add_answer(web_db, add_card(web_db), "<b>mine</b>", feedback="<script>theirs()</script>")

    page = todays_page(client)

    assert "<b>mine</b>" not in page
    assert "<script>theirs" not in page
    assert "&lt;b&gt;mine&lt;/b&gt;" in page
    assert "&lt;script&gt;theirs()&lt;/script&gt;" in page


def test_a_very_long_answer_and_feedback_are_saved_and_shown(client, web_db, fake_provider, saved_reviews):
    add_card(web_db)
    long_answer = "judgement " * 20_000
    long_feedback = "x" * 100_000
    fake_provider.queue({"verdict": "partial", "feedback": long_feedback})

    start_quiz(client).tap("Check my answer", answer_text=long_answer).rate("Partly")

    (review,) = saved_reviews()
    assert (review.answer_text, review.feedback) == (long_answer, long_feedback)
    assert long_feedback in todays_page(client)


def test_an_edited_card_shows_its_new_question_with_my_old_answer(client, web_db):
    card = add_card(web_db)
    add_answer(web_db, card, "My old answer.")
    client.post(
        f"/cards/{card.id}",
        data={"question": "What disturbs us?", "answer": card.answer, "origin": "topic"},
    )

    text = visible_text(todays_page(client))

    assert "What disturbs us?" in text
    assert "My old answer." in text


def test_a_removed_card_is_still_shown(client, web_db):
    card = add_card(web_db)
    add_answer(web_db, card)
    client.post(f"/cards/{card.id}/remove")

    assert card.question in todays_page(client)


@pytest.mark.parametrize("day", ["today", "2000-01-01"])
def test_a_day_without_answers_says_so(client, day):
    day = current_quiz_day() if day == "today" else day

    response = client.get(f"/history/{day}")

    assert response.status_code == 200
    assert "No answers on this day." in response.text


@pytest.mark.parametrize(
    "url",
    [
        "/history/abc",
        "/history/2026-02-30",
        "/history?until=abc",
        "/history/9999-12-31",
        "/history/0001-01-01",
        "/history?until=9999-12-31",
        "/history?until=0001-01-01",
    ],
)
def test_an_address_without_a_possible_day_is_refused(client, url):
    assert client.get(url).status_code == 422


# --- Getting there --------------------------------------------------------------------------------


def test_the_done_screen_links_to_todays_answers(client, web_db):
    add_card(web_db)

    done = start_quiz(client).tap("I don't know").rate("Not at all")

    assert f'<a href="/history/{current_quiz_day()}">See today\'s answers</a>' in done.html
    assert f'href="/history/{current_quiz_day()}"' in QuizPage(client, client.get("/quiz")).html


def test_an_unfinished_quiz_shows_the_answers_so_far(client, web_db, fake_provider):
    for _ in range(2):
        add_card(web_db)
    fake_provider.queue(LLMError("Ollama is not running"))
    start_quiz(client).tap("Check my answer", answer_text="So far.").rate("Well")

    page = todays_page(client)

    assert page.count('class="panel"') == 1
    assert "So far." in page


# --- Dates ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "words"),
    [
        (date(2027, 1, 2), "Today"),
        (date(2027, 1, 1), "Yesterday"),
        (date(2027, 1, 3), "Sunday 3 January"),
        (date(2026, 12, 26), "Saturday 26 December 2026"),
    ],
)
def test_day_in_words(day, words):
    assert day_in_words(day, date(2027, 1, 2)) == words


def test_yesterday_is_also_said_across_the_new_year():
    assert day_in_words(date(2026, 12, 31), date(2027, 1, 1)) == "Yesterday"


@pytest.mark.parametrize(
    ("day", "words"),
    [(date(2026, 12, 3), "3 Dec"), (date(2025, 12, 3), "3 Dec 2025")],
)
def test_short_date(day, words):
    assert short_date(day, date(2026, 12, 28)) == words
