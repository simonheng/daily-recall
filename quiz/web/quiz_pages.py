"""Makes the quiz pages: the question, the answer and the done screen.

How a route that answers a card starts is in quiz/web/current_question.py.
"""

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from quiz.daily_quiz import current_card, todays_quiz
from quiz.library import topic_titles_of_card
from quiz.models import Card, Rating
from quiz.question_types.registry import load_content
from quiz.sessions import streak_summary
from quiz.web.current_question import CurrentQuestion, NotTheCurrentCardError
from quiz.web.helpers import current_quiz_day, htmx_redirect, open_db, templates

RATING_LABELS = {
    Rating.AGAIN: "Again",
    Rating.HARD: "Hard",
    Rating.GOOD: "Good",
    Rating.EASY: "Easy",
}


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

    context = {"streak": streak_summary(db, current_quiz_day())}
    return render_quiz_part(request, "partials/quiz_done.html", context, page_template)


def render_question(question: CurrentQuestion, step: dict, page_template: str = "") -> Response:
    """The question at one of its steps (see QuestionType.first_step)."""
    card = question.card
    topic_titles = [] if load_content(card).hides_topic_title else topic_titles_of_card(card)
    context = {"card": card, "topic_titles": topic_titles, "quiz": question.quiz, "notice": "", **step}
    return render_quiz_part(question.request, "partials/quiz_question.html", context, page_template)


def render_saved_answer(question: CurrentQuestion, rating: int, details: dict) -> Response:
    """The answer to a tap question. The app has checked and saved it, so only "Next" is left."""
    context = answer_context(question.card) | details | {"saved_rating": RATING_LABELS[rating]}
    return render_quiz_part(question.request, "partials/quiz_answer.html", context)


def render_answer_to_rate(
    question: CurrentQuestion,
    answer_text: str,
    suggested_rating: int | None = None,
    notice: str = "",
    details: dict | None = None,
) -> Response:
    """The answer to a typed question, with the four rating buttons.

    `answer_text` is saved with the review. `details` are extra values for the type's template in
    templates/answers/.
    """
    context = answer_context(question.card) | {
        "answer_text": answer_text,
        "suggested_rating": suggested_rating,
        "notice": notice,
        "rating_labels": RATING_LABELS,
        # Always empty here: after rating, the next card comes. The grade and the checked guess come with
        # `details`, when there are any.
        "saved_rating": "",
        "grade": None,
        "guess_is_right": None,
    }
    context.update(details or {})
    return render_quiz_part(question.request, "partials/quiz_answer.html", context)


def answer_context(card: Card) -> dict:
    return {"card": card, "content": load_content(card), "topic_titles": topic_titles_of_card(card)}


def render_quiz_part(
    request: Request, partial_template: str, context: dict, page_template: str = ""
) -> Response:
    """Render the part of the page that HTMX swaps, or the whole page around it."""
    context = context | {"partial_template": partial_template}
    return templates.TemplateResponse(request, page_template or partial_template, context)
