"""Tests for quiz/question_types/defend_view.py: the notes of the debate, the objection and the verdict."""

import pytest
from sqlalchemy.orm import Session

from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.llm.grading import Grade
from quiz.question_types.defend_view import judge_debate, notes_for_debate, raise_objection
from quiz.question_types.kinds import Kind
from tests.factories import make_card, make_source, make_topic

VIEW = "Assyria was the first empire in history."
NOTES = "Assyria ruled many peoples through governors. Sargon of Akkad had done so long before."


def judge(provider: FakeProvider, argument: str = "It had governors.", reply: str = "On a small scale."):
    return judge_debate(
        provider,
        view=VIEW,
        notes=NOTES,
        expected_argument="It ruled other peoples through governors.",
        argument=argument,
        objection="Akkad came earlier, did it not?",
        reply=reply,
    )


def test_objection_is_based_on_view_notes_and_argument():
    provider = FakeProvider([{"objection": " Your notes say Akkad did so earlier. What is new here? "}])

    objection = raise_objection(provider, VIEW, NOTES, "It had governors.")

    assert objection == "Your notes say Akkad did so earlier. What is new here?"
    prompt = provider.calls[0].user
    assert all(text in prompt for text in [VIEW, NOTES, "It had governors."])


@pytest.mark.parametrize("response", [{}, {"objection": "  "}, {"objection": None}, {"objection": ["Why?"]}])
def test_missing_objection_raises_llm_error(response):
    with pytest.raises(LLMError):
        raise_objection(FakeProvider([response]), VIEW, NOTES, "It had governors.")


def test_blank_argument_gets_a_request_to_make_a_case_without_calling_llm():
    provider = FakeProvider()

    assert "not made a case" in raise_objection(provider, VIEW, NOTES, "  \n")
    assert provider.calls == []


def test_verdict_looks_at_the_whole_debate():
    provider = FakeProvider([{"verdict": "partial", "feedback": "Good point about governors."}])

    grade = judge(provider)

    assert grade == Grade(verdict="partial", feedback="Good point about governors.")
    prompt = provider.calls[0].user
    everything_said = ["It had governors.", "Akkad came earlier, did it not?", "On a small scale."]
    assert all(text in prompt for text in [VIEW, NOTES, "ruled other peoples", *everything_said])


@pytest.mark.parametrize("blank_message", [{"argument": " "}, {"reply": "\n"}])
def test_a_blank_message_is_judged_wrong_without_calling_llm(blank_message):
    provider = FakeProvider()

    grade = judge(provider, **blank_message)

    assert grade.verdict == "wrong"
    assert grade.feedback
    assert provider.calls == []


def test_unknown_verdict_raises_llm_error():
    with pytest.raises(LLMError):
        judge(FakeProvider([{"verdict": "draw", "feedback": ""}]))


# --- The notes of the debate ----------------------------------------------------------------------


def test_the_notes_of_a_debate_are_the_section_with_the_quote(db: Session):
    first_part = "## One\n" + "Sargon ruled Akkad long ago. " * 40
    second_part = "## Two\n" + "Assyria ruled through governors. " * 40
    source = make_source(db, make_topic(db), text=f"{first_part}\n\n{second_part}")
    card = make_card(db, source, Kind.DEFEND_VIEW, source_quote="Assyria ruled through governors.")

    notes = notes_for_debate(card)

    assert "Assyria ruled through governors." in notes
    assert "Sargon" not in notes


def test_the_quote_stands_in_when_no_section_has_it(db: Session):
    source = make_source(db, make_topic(db), text="Other notes.")
    card = make_card(db, source, Kind.DEFEND_VIEW, source_quote="Assyria ruled through governors.")

    assert notes_for_debate(card) == "Assyria ruled through governors."
