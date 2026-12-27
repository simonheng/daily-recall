"""Grade an answer the reader typed."""

from dataclasses import dataclass
from typing import Literal

from quiz.llm.answer_prompts import (
    GRADING_SCHEMA,
    GRADING_SYSTEM_PROMPT,
    GRADING_USER_PROMPT,
    VERDICTS,
)
from quiz.llm.base import LLMError, LLMProvider
from quiz.models import Rating

Verdict = Literal["correct", "partial", "wrong"]

RATING_FOR_VERDICT = {
    "correct": Rating.GOOD,
    "partial": Rating.HARD,
    "wrong": Rating.AGAIN,
}


@dataclass
class Grade:
    verdict: Verdict
    feedback: str

    @property
    def suggested_rating(self) -> int:
        return RATING_FOR_VERDICT[self.verdict]


def grade_answer(
    provider: LLMProvider, question: str, expected_answer: str, source_quote: str, user_answer: str
) -> Grade:
    """Ask the LLM whether the user's answer matches the expected one. Raises LLMError on failure.

    For a compare_topics card, pass the quotes from both topics as `source_quote`.
    """
    if not user_answer.strip():
        return Grade(verdict="wrong", feedback="You did not write an answer.")

    user_prompt = GRADING_USER_PROMPT.format(
        question=question,
        expected_answer=expected_answer,
        source_quote=source_quote,
        user_answer=user_answer,
    )
    response = provider.complete_json(GRADING_SYSTEM_PROMPT, user_prompt, GRADING_SCHEMA)
    return grade_from_response(response)


def grade_from_response(response: dict) -> Grade:
    """Read the LLM's verdict and feedback. Raises LLMError when there is no usable verdict."""
    verdict = response.get("verdict")
    if verdict not in VERDICTS:
        raise LLMError(f"The model gave an unknown verdict: {verdict!r}")
    feedback = response.get("feedback")
    if not isinstance(feedback, str):
        feedback = ""
    return Grade(verdict=verdict, feedback=feedback.strip())
