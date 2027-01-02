"""Makes the quiz pages: the question, the answer and the done screen.

How a route that answers a card starts is in quiz/web/current_question.py.
"""

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from quiz.daily_quiz import current_card, todays_quiz
from quiz.library import topic_titles_of_card, topics_in_progress
from quiz.models import Card, Rating
from quiz.question_types.registry import load_content
from quiz.quiz_days import utc_now
from quiz.sessions import quiz_days_until, streak_summary
from quiz.web.current_question import CurrentQuestion, NotTheCurrentCardError
from quiz.web.helpers import (
    current_quiz_day,
    htmx_redirect,
    open_db,
    quiz_button_context,
    templates,
)

# The names of the ratings on the pages. They answer "How well did you know it?".
RATING_LABELS = {
    Rating.AGAIN: "Not at all",
    Rating.HARD: "Partly",
    Rating.GOOD: "Well",
    Rating.EASY: "Perfectly",
}
AVERAGE_DAYS_PER_MONTH = 365.25 / 12


def when_it_comes_back(days: int) -> str:
    """A number of days from today in words: "tomorrow", "in 3 days", "in 2 weeks"..."""
    if days == 1:
        return "tomorrow"
    if days < 14:
        return f"in {days} days"
    if days < 60:
        return f"in {round(days / 7)} weeks"
    if days < 2 * 365:
        return f"in {round(days / AVERAGE_DAYS_PER_MONTH)} months"
    return f"in {round(days / 365.25)} years"


def show_current_card(request: Request, _error: NotTheCurrentCardError) -> Response:
    """What the app answers to NotTheCurrentCardError."""
    with open_db(request) as db:
        return render_current_card(request, db)


def render_current_card(request: Request, db: Session, page_template: str = "") -> Response:
    """The current card's question, or the done screen. As a whole page when page_template is given.

    Goes to the home page when no quiz was started today.
    """
    quiz = todays_quiz(db, current_quiz_day())
    if quiz is None:
        return htmx_redirect("/")

    card = current_card(db, quiz)
    if card is not None:
        question = CurrentQuestion(request, db, quiz, card)
        return render_question(question, load_content(card).first_step(card), page_template)

    # The topics before the button, as on the home page (see today_context in routes/quiz.py).
    context = {
        "today": quiz.day,
        "streak": streak_summary(db, current_quiz_day()),
        "topics_in_progress": topics_in_progress(db),
        **quiz_button_context(db),
    }
    return render_quiz_part(request, "partials/quiz_done.html", context, page_template)


def render_question(question: CurrentQuestion, step: dict, page_template: str = "") -> Response:
    """The question at one of its steps (see QuestionType.first_step)."""
    card = question.card
    topic_titles = [] if load_content(card).hides_topic_title else topic_titles_of_card(card)
    context = {"card": card, "topic_titles": topic_titles, "quiz": question.quiz, "notice": "", **step}
    return render_quiz_part(question.request, "partials/quiz_question.html", context, page_template)


def render_saved_answer(question: CurrentQuestion, details: dict) -> Response:
    """The answer to a tap question. The app has checked and saved it, so only "Next" is left."""
    days = quiz_days_until(question.card.due, utc_now())
    context = answer_context(question.card) | details | {"saved_return_time": when_it_comes_back(days)}
    return render_quiz_part(question.request, "partials/quiz_answer.html", context)


def render_answer_to_rate(
    question: CurrentQuestion,
    answer_text: str,
    suggested_rating: int | None = None,
    notice: str = "",
    details: dict | None = None,
) -> Response:
    """The answer to a typed question, with the four ratings to choose from.

    `answer_text` is saved with the review. `details` are extra values for the type's template in
    templates/answers/.
    """
    context = answer_context(question.card) | {
        "answer_text": answer_text,
        "suggested_rating": suggested_rating,
        "notice": notice,
        "rating_labels": RATING_LABELS,
        # Always empty here: the answer is not saved yet. The grade and the checked guess come with `details`,
        # when there are any.
        "saved_return_time": "",
        "grade": None,
        "guess_is_right": None,
    }
    context.update(details or {})
    return render_quiz_part(question.request, "partials/quiz_answer.html", context)


def ask_for_rating(request: Request) -> Response:
    """Says that no rating was chosen. Only that message is put on the page, so the answer on it stays."""
    headers = {"HX-Retarget": "#rating-notice", "HX-Reswap": "innerHTML"}
    return templates.TemplateResponse(request, "partials/rating_missing.html", headers=headers)


def answer_context(card: Card) -> dict:
    return {"card": card, "content": load_content(card), "topic_titles": topic_titles_of_card(card)}


def render_quiz_part(
    request: Request, partial_template: str, context: dict, page_template: str = ""
) -> Response:
    """Render the part of the page that HTMX swaps, or the whole page around it."""
    context = context | {"partial_template": partial_template}
    return templates.TemplateResponse(request, page_template or partial_template, context)
