import pytest

from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.llm.grading import Grade, grade_answer
from quiz.models import Rating


def grade(provider: FakeProvider, user_answer: str = "From how we judge things") -> Grade:
    return grade_answer(
        provider,
        question="Where does our disturbance come from?",
        expected_answer="From our own judgements.",
        source_quote="our disturbance comes only from our own judgements",
        user_answer=user_answer,
    )


def test_returns_verdict_and_feedback_and_sends_everything_in_prompt():
    provider = FakeProvider([{"verdict": "correct", "feedback": " Right: it is our judgements. "}])

    result = grade(provider)

    assert result == Grade(verdict="correct", feedback="Right: it is our judgements.")
    prompt = provider.calls[0].user
    assert "Where does our disturbance" in prompt
    assert "From our own judgements." in prompt
    assert "From how we judge things" in prompt


@pytest.mark.parametrize(
    "verdict, rating",
    [("correct", Rating.GOOD), ("partial", Rating.HARD), ("wrong", Rating.AGAIN)],
)
def test_suggested_rating(verdict, rating):
    assert Grade(verdict=verdict, feedback="").suggested_rating == rating


@pytest.mark.parametrize("verdict", ["maybe", None, ["correct"], {"verdict": "correct"}])
def test_unknown_verdict_raises_llm_error(verdict):
    provider = FakeProvider([{"verdict": verdict, "feedback": "?"}])

    with pytest.raises(LLMError):
        grade(provider)


def test_missing_feedback_becomes_empty():
    provider = FakeProvider([{"verdict": "partial"}])

    assert grade(provider).feedback == ""


def test_empty_answer_is_wrong_without_calling_llm():
    provider = FakeProvider()

    result = grade(provider, user_answer="   ")

    assert result.verdict == "wrong"
    assert provider.calls == []
