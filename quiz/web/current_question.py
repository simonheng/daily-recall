"""How a route that answers a card starts: it gets the question the quiz is on, ready to use.

The route asks for it with a parameter, `question: OpenedQuestion`. FastAPI sees the type and calls
open_question() for it.

Every answer form sends the card id. If it is not the card today's quiz is on (a double tap, the back button,
an old tab, or a card that was answered or removed on another device), the answer is ignored and the current
card is shown again, so a card is never rated twice by accident.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Form, HTTPException, Request
from sqlalchemy.orm import Session

from quiz.daily_quiz import answer_current_card, current_card, todays_quiz
from quiz.models import Card, DailyQuiz
from quiz.question_types.base import QuestionType
from quiz.question_types.registry import load_content
from quiz.quiz_days import utc_now
from quiz.web.helpers import current_quiz_day, open_db


def refuse(reason: str) -> HTTPException:
    """The error for values that can't come from the quiz page. Raise it before anything is saved."""
    return HTTPException(status_code=422, detail=reason)


class NotTheCurrentCardError(Exception):
    """A form was about another card than the current one. Show the current card instead."""


@dataclass
class CurrentQuestion:
    """The question the quiz is on. A route gets it as a parameter (see open_question)."""

    request: Request
    db: Session
    quiz: DailyQuiz
    card: Card

    def must_be[Content: QuestionType](self, *question_types: type[Content]) -> Content:
        """The card's content. Refuses a form that belongs to another question type."""
        content = load_content(self.card)
        if not isinstance(content, question_types):
            raise refuse("This question is not answered this way.")
        return content

    def save(self, rating: int, answer_text: str, feedback: str = "") -> None:
        """Save the rating and move the quiz on to the next card.

        It is in the database for good once the route is done (see open_question).
        """
        answer_current_card(self.db, self.quiz, rating, answer_text, utc_now(), feedback)


def open_question(request: Request, card_id: Annotated[int, Form()]) -> Iterator[CurrentQuestion]:
    """Gets a route its question. FastAPI calls this, our own code never does.

    For every route with a parameter of the type OpenedQuestion, one request goes like this:

    1. FastAPI reads `card_id` from the form and calls this function.
    2. This function opens the database and looks up the current card. When there is no quiz today or the
       form is about another card, it raises NotTheCurrentCardError: the route does not run, and the app
       shows where the quiz is instead (see show_current_card in quiz_pages.py).
    3. At `yield`, the route runs, with the CurrentQuestion as its `question`.
    4. When the route is done, this function goes on after `yield`. Leaving `open_db` saves everything the
       route changed, or undoes all of it when the route raised an error.
    5. Then the page is sent.
    """
    with open_db(request) as db:
        quiz = todays_quiz(db, current_quiz_day())
        if quiz is None:
            raise NotTheCurrentCardError
        card = current_card(db, quiz)
        if card is None or card.id != card_id:
            raise NotTheCurrentCardError
        yield CurrentQuestion(request, db, quiz, card)


# The type a route gives its parameter. It tells FastAPI: get this from open_question().
# scope="function" is what makes step 4 come before step 5. Without it FastAPI sends the page first and saves
# afterwards, and the user would read "This card comes back in 2 days." also when saving fails.
OpenedQuestion = Annotated[CurrentQuestion, Depends(open_question, scope="function")]
