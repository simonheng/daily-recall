"""Home page and the frame of the daily quiz: start, show the current card, rate, remove, next.

The cards are shown one at a time, swapped in place by HTMX. How a question is answered depends on its type
(see docs/QUESTION-TYPES.md):

- multiple choice and "Around the same time": tap an option (/quiz/choose). Right or wrong decides the rating,
  which is saved at once.
- order, match, timeline, sort, spot the mistake: see routes/puzzles.py. Also saved at once, after at most
  one retry.
- typed questions: see routes/typed_answers.py. They end with a choice of four ratings, the suggested one
  selected, which comes back here (/quiz/rate).

Every answer page goes on with "Next": after a tap question it asks for the next card (/quiz/current), after a
typed one it sends the rating.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from quiz.cards.states import remove_card
from quiz.daily_quiz import start_quiz, todays_quiz
from quiz.library import topics_in_progress
from quiz.models import Card, Rating
from quiz.question_types.base import TypedQuestion
from quiz.question_types.multiple_choice import MultipleChoice
from quiz.question_types.same_time import SameTime
from quiz.quiz_days import utc_now
from quiz.sessions import StreakSummary, streak_summary
from quiz.web.current_question import OpenedQuestion, refuse
from quiz.web.helpers import (
    current_quiz_day,
    fingerprint,
    open_db,
    quiz_button_context,
    short_date,
    templates,
    unchanged,
)
from quiz.web.quiz_pages import ask_for_rating, render_current_card, render_saved_answer

router = APIRouter()


@router.get("/")
def home(request: Request) -> Response:
    today = current_quiz_day()
    with open_db(request) as db:
        streak = streak_summary(db, today)
        context = {"streak": streak, "best_note": best_streak_note(streak, today), **today_context(db)}
        return templates.TemplateResponse(request, "home.html", context)


@router.get("/today/progress")
def today_progress(request: Request, shown: str = "") -> Response:
    """Polled by the home page every 5 seconds while cards are being made. `shown` is what it shows now."""
    with open_db(request) as db:
        context = today_context(db)
        if context["topics_in_progress"] and context["fingerprint"] == shown:
            return unchanged()
        context["is_oob"] = True
        return templates.TemplateResponse(request, "partials/today_progress_update.html", context)


@router.post("/quiz/start")
def start_todays_quiz(request: Request) -> Response:
    """Start today's quiz or an extra round, or go on with the quiz in progress."""
    try:
        with open_db(request) as db:
            quiz = start_quiz(db, utc_now())
    except IntegrityError:
        # Another device started today's quiz at the same moment. That quiz is the one.
        return RedirectResponse("/quiz", status_code=303)
    if quiz is None:
        return RedirectResponse("/", status_code=303)
    return RedirectResponse("/quiz", status_code=303)


@router.get("/quiz")
def quiz_page(request: Request) -> Response:
    with open_db(request) as db:
        if todays_quiz(db, current_quiz_day()) is None:
            return RedirectResponse("/", status_code=303)
        return render_current_card(request, db, page_template="quiz.html")


@router.get("/quiz/current")
def next_card(request: Request) -> Response:
    """The card the quiz is on now, or the done screen. Used by the "Next" button."""
    with open_db(request) as db:
        return render_current_card(request, db)


@router.post("/quiz/choose")
def choose_option(question: OpenedQuestion, choice: Annotated[str, Form()]) -> Response:
    """A tap on one of four choices: the rating follows from the answer (right = Good, wrong = Again) and is
    saved now.
    """
    question.must_be(MultipleChoice, SameTime)
    if choice not in (question.card.choices or []):
        raise refuse("This is not one of the choices.")

    is_correct = choice == question.card.answer
    rating = Rating.GOOD if is_correct else Rating.AGAIN
    question.save(rating, choice)
    details = {"chosen_option": choice, "is_correct": is_correct}
    return render_saved_answer(question, details)


@router.post("/quiz/rate")
def rate_card(
    question: OpenedQuestion,
    rating: Annotated[Rating | None, Form()] = None,
    answer_text: Annotated[str, Form()] = "",
    feedback: Annotated[str, Form()] = "",
) -> Response:
    """Save the user's rating of a typed question and show the next card."""
    question.must_be(TypedQuestion)
    if rating is None:
        return ask_for_rating(question.request)
    question.save(rating, answer_text, feedback)
    return render_current_card(question.request, question.db)


@router.post("/quiz/remove")
def remove_card_during_quiz(request: Request, card_id: Annotated[int, Form()]) -> Response:
    """Remove a bad card. The quiz moves past it without a rating."""
    with open_db(request) as db:
        card = db.get(Card, card_id)
        if card is not None:
            remove_card(db, card)
        return render_current_card(request, db)


def best_streak_note(streak: StreakSummary, today: date) -> str:
    """What the tile of the best streak says about when it was. "" without a streak."""
    if streak.best == 0:
        return ""
    if streak.best_ended_on is None:
        return "current"
    return f"ended {short_date(streak.best_ended_on, today)}"


def today_context(db: Session) -> dict:
    """What the home page shows below the streak: the quiz button, and the topics cards are being made for."""
    # The topics first. Cards that are done while this runs are then counted by the button, and the page still
    # asks for an update. The other way round it could keep the old number for good.
    topics = topics_in_progress(db)
    button = quiz_button_context(db)
    quiz = button["quiz"]
    quiz_shown = (quiz.cards_done, quiz.total) if quiz else None
    topics_shown = [(topic.id, topic.title) for topic in topics]
    return {
        **button,
        "topics_in_progress": topics,
        "fingerprint": fingerprint(button["cards_for_today"], quiz_shown, topics_shown),
        "is_oob": False,
    }
