"""The typed questions: free text, compare across topics, who am I, and defend a view.

- free text and compare: type an answer (/quiz/grade) and the LLM grades it.
- who am I: guess (/quiz/guess) or ask for the next clue (/quiz/next-clue). A wrong guess also gives the next
  clue; after the last clue the card ends.
- defend a view: make a case (/quiz/argue), read the LLM's objection, reply to it (/quiz/reply), and get the
  verdict.

All of them end on the answer page with a suggested rating, which the user confirms or overrides (/quiz/rate
in routes/quiz.py). Nothing is saved before that. "I don't know" (/quiz/dont-know) goes straight to that page
and never calls the LLM. When the LLM fails, the page shows the answer and the user rates themselves.
"""

from typing import Annotated

from fastapi import APIRouter, FastAPI, Form
from fastapi.responses import Response

from quiz.llm.base import LLMError
from quiz.llm.grading import Grade, grade_answer
from quiz.models import Card, Rating
from quiz.notes.texts import simplified_text
from quiz.question_types.base import TypedQuestion
from quiz.question_types.compare_topics import CompareTopics
from quiz.question_types.defend_view import (
    Debate,
    DefendView,
    argument_step,
    judge_debate,
    notes_for_debate,
    raise_objection,
    reply_step,
)
from quiz.question_types.free_text import FreeText
from quiz.question_types.who_am_i import WhoAmI, is_right_guess
from quiz.web.current_question import CurrentQuestion, OpenedQuestion, refuse
from quiz.web.helpers import answer_checker_for
from quiz.web.quiz_pages import render_answer_to_rate, render_question

router = APIRouter()

LLM_UNAVAILABLE_NOTICE = (
    "Couldn't reach the model that checks your answers, so rate yourself this time. "
    "The Settings page shows which model that is."
)
MISSING_GUESS_NOTICE = "Type a guess first."
MISSING_ARGUMENT_NOTICE = "Write down your case first, or tap “I don't know”."
MISSING_REPLY_NOTICE = "Write down your reply first, or tap “I don't know”."

TypedText = Annotated[str, Form()]


# --- Free text and compare across topics -----------------------------------------------------------


@router.post("/quiz/grade")
def grade_typed_answer(question: OpenedQuestion, answer_text: TypedText = "") -> Response:
    content = question.must_be(FreeText, CompareTopics)
    card = question.card
    quotes = content.quotes_for_grading(card)
    try:
        provider = answer_checker_for(question.request.app)
        grade = grade_answer(provider, card.question, card.answer, quotes, answer_text)
    except LLMError:
        return render_answer_to_rate(question, answer_text, notice=LLM_UNAVAILABLE_NOTICE)
    return render_answer_to_rate(question, answer_text, grade.suggested_rating, details={"grade": grade})


# --- Who or what am I -----------------------------------------------------------------------------


@router.post("/quiz/guess")
def guess_who_am_i(
    question: OpenedQuestion, clues_shown: Annotated[int, Form()], guess: TypedText = ""
) -> Response:
    """Check a guess. A wrong one gives the next clue, or ends the card when there are no more clues."""
    content = question.must_be(WhoAmI)
    card = question.card
    guess = guess.strip()
    clue_count = len(content.clues)
    if clues_shown not in range(1, clue_count + 1):
        raise refuse("There are not that many clues.")
    if not guess:
        step = content.step(clues_shown, notice=MISSING_GUESS_NOTICE)
        return render_question(question, step)

    try:
        is_right = is_right_answer(question.request.app, card, guess)
    except LLMError:
        return render_answer_to_rate(question, guess, notice=LLM_UNAVAILABLE_NOTICE)

    if not is_right and clues_shown < clue_count:
        next_clue = content.step(clues_shown + 1, wrong_guess=guess)
        return render_question(question, next_clue)

    rating = content.clue_rating(clues_shown) if is_right else Rating.AGAIN
    details = {"guess_is_right": is_right, "clues_shown": clues_shown}
    return render_answer_to_rate(question, guess, rating, details=details)


@router.post("/quiz/next-clue")
def show_next_clue(question: OpenedQuestion, clues_shown: Annotated[int, Form()]) -> Response:
    content = question.must_be(WhoAmI)
    clue_count = len(content.clues)
    if clues_shown not in range(1, clue_count):
        raise refuse("There is no next clue.")
    return render_question(question, content.step(clues_shown + 1))


def is_right_answer(app: FastAPI, card: Card, guess: str) -> bool:
    """Raises LLMError when the guess is not literally the answer and the LLM can't judge it."""
    if simplified_text(guess) == simplified_text(card.answer):
        # Checked before anything else, so that an exact answer also counts when the LLM does not work.
        return True
    return is_right_guess(answer_checker_for(app), card.answer, guess)


# --- Defend a view --------------------------------------------------------------------------------


@router.post("/quiz/argue")
def make_a_case(question: OpenedQuestion, argument: TypedText = "") -> Response:
    """Round one: the LLM answers the user's case with an objection."""
    question.must_be(DefendView)
    card = question.card
    if not argument.strip():
        return render_question(question, argument_step(MISSING_ARGUMENT_NOTICE))

    try:
        provider = answer_checker_for(question.request.app)
        objection = raise_objection(provider, card.question, notes_for_debate(card), argument)
    except LLMError:
        debate = Debate(argument)
        return render_debate_answer(question, debate, notice=LLM_UNAVAILABLE_NOTICE)
    return render_question(question, reply_step(argument, objection))


@router.post("/quiz/reply")
def reply_to_objection(
    question: OpenedQuestion,
    argument: TypedText = "",
    objection: TypedText = "",
    reply: TypedText = "",
) -> Response:
    """Round two: the LLM judges the whole debate."""
    question.must_be(DefendView)
    card = question.card
    if not argument.strip() or not objection.strip():
        raise refuse("There is no second round without a first one.")
    if not reply.strip():
        step = reply_step(argument, objection, MISSING_REPLY_NOTICE)
        return render_question(question, step)

    debate = Debate(argument, objection, reply)
    try:
        grade = judge_debate(
            answer_checker_for(question.request.app),
            view=card.question,
            notes=notes_for_debate(card),
            expected_argument=card.answer,
            argument=argument,
            objection=objection,
            reply=reply,
        )
    except LLMError:
        return render_debate_answer(question, debate, notice=LLM_UNAVAILABLE_NOTICE)
    return render_debate_answer(question, debate, grade)


def render_debate_answer(
    question: CurrentQuestion, debate: Debate, grade: Grade | None = None, notice: str = ""
) -> Response:
    suggested_rating = grade.suggested_rating if grade is not None else None
    details = {"debate": debate, "grade": grade}
    return render_answer_to_rate(question, debate.as_text(), suggested_rating, notice, details)


# --- I don't know ---------------------------------------------------------------------------------


@router.post("/quiz/dont-know")
def dont_know(
    question: OpenedQuestion,
    answer_text: TypedText = "",
    guess: TypedText = "",
    argument: TypedText = "",
    objection: TypedText = "",
    reply: TypedText = "",
) -> Response:
    """Show the answer and suggest Again. What was typed so far stays visible; which fields there are
    depends on the question type and the step."""
    content = question.must_be(TypedQuestion)
    details = {}
    if isinstance(content, WhoAmI):
        answer_text = guess.strip()
    if isinstance(content, DefendView):
        debate = Debate(argument, objection, reply)
        details = {"debate": debate}
        answer_text = debate.as_text()
    return render_answer_to_rate(question, answer_text, Rating.AGAIN, details=details)
