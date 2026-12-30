"""One model makes the cards and another checks the answers: each is asked only for its own work."""

import pytest

from quiz.config import Settings
from quiz.llm.answer_prompts import GRADING_SYSTEM_PROMPT
from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.question_types.compare_topics import COMPARISON_PROMPT
from quiz.question_types.kinds import Kind
from tests.factories import make_example_card, make_source, make_topic
from tests.quiz_page import start_quiz
from tests.raw_cards import (
    GOOD_ANSWER,
    NO_OTHER_ANSWERS,
    importance_answer,
    other_answers_response,
)

NOTHING_SUITABLE = {"cards": []}
STOIC_NOTES = "The Stoics say that virtue alone brings happiness, and that fortune cannot harm the sage."
PLATO_NOTES = "Plato shows that virtue brings happiness even when fortune turns against the sage."
CORRECT = {"verdict": "correct", "feedback": "Well put."}


@pytest.fixture
def card_maker() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def answer_checker(fake_provider) -> FakeProvider:
    return fake_provider


@pytest.fixture
def web_app(tmp_path, answer_checker, card_maker):
    """Replaces the app of conftest.py, so that `client` and `web_db` use two models."""
    from quiz.web.app import create_app

    settings = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'test.db'}")
    return create_app(
        settings=settings, provider=answer_checker, card_maker=card_maker, run_jobs_in_background=False
    )


def test_adding_notes_asks_only_the_card_maker_also_for_a_comparison(
    client, web_db, card_maker, answer_checker
):
    make_source(web_db, make_topic(web_db, title="The Republic"), text=PLATO_NOTES)
    topic = make_topic(web_db)
    web_db.commit()
    for _ in range(3):
        card_maker.queue(NOTHING_SUITABLE)

    client.post(f"/topics/{topic.id}/notes", data={"pasted_text": STOIC_NOTES})

    assert len(card_maker.calls) == 3
    assert card_maker.calls[-1].system == COMPARISON_PROMPT.system
    assert answer_checker.calls == []


TYPED_CARD = {
    "kind": "free_text",
    "question": "What cannot harm the sage?",
    "answer": "Fortune.",
    "choices": [],
    "source_quote": "fortune cannot harm the sage",
}


@pytest.mark.parametrize(
    ("other_answers", "rewrite", "grades"),
    [
        (other_answers_response("Other people."), [{"possible": False}], 1),
        (NO_OTHER_ANSWERS, [], 0),
    ],
    ids=["a suspected card", "no suspected card"],
)
def test_the_answer_checker_only_grades_the_other_answer_to_a_new_card(
    client, web_db, card_maker, answer_checker, other_answers, rewrite, grades
):
    topic = make_topic(web_db)
    web_db.commit()
    card = {"cards": [TYPED_CARD]}
    for response in [card, GOOD_ANSWER, importance_answer("2"), other_answers, *rewrite, NOTHING_SUITABLE]:
        card_maker.queue(response)
    if grades:
        answer_checker.queue({"verdict": "wrong", "feedback": ""})

    client.post(f"/topics/{topic.id}/notes", data={"pasted_text": STOIC_NOTES})

    assert [call.system for call in answer_checker.calls] == [GRADING_SYSTEM_PROMPT] * grades
    assert card_maker.responses == []
    assert GRADING_SYSTEM_PROMPT not in [call.system for call in card_maker.calls]


def test_regenerating_asks_only_the_card_maker(client, web_db, card_maker, answer_checker):
    source = make_source(web_db, make_topic(web_db), text=STOIC_NOTES)
    web_db.commit()
    for _ in range(2):
        card_maker.queue(NOTHING_SUITABLE)

    client.post(f"/sources/{source.id}/regenerate")

    assert len(card_maker.calls) == 2
    assert answer_checker.calls == []


@pytest.mark.parametrize(
    ("kind", "button", "typed_fields", "reply"),
    [
        (Kind.FREE_TEXT, "Check my answer", {"answer_text": "Judgements"}, CORRECT),
        (Kind.WHO_AM_I, "Guess", {"guess": "The emperor"}, {"same": True}),
        (Kind.DEFEND_VIEW, "Make my case", {"argument": "It is up to me."}, {"objection": "Is it?"}),
    ],
    ids=["typed answer", "guess", "objection"],
)
def test_the_quiz_asks_only_the_answer_checker(
    client, web_db, card_maker, answer_checker, kind, button, typed_fields, reply
):
    make_example_card(web_db, kind)
    web_db.commit()
    answer_checker.queue(reply)

    start_quiz(client).tap(button, **typed_fields)

    assert len(answer_checker.calls) == 1
    assert card_maker.calls == []


def test_the_verdict_of_a_debate_comes_from_the_answer_checker(client, web_db, card_maker, answer_checker):
    make_example_card(web_db, Kind.DEFEND_VIEW)
    web_db.commit()
    answer_checker.queue({"objection": "Is it?"})
    answer_checker.queue(CORRECT)

    page = start_quiz(client).tap("Make my case", argument="It is up to me.")
    page = page.tap("Send my reply", reply="It is.")

    assert "Well put." in page.text
    assert len(answer_checker.calls) == 2
    assert card_maker.calls == []


def test_a_card_maker_that_fails_leaves_the_quiz_working(client, web_db, card_maker, answer_checker):
    topic_id = make_example_card(web_db, Kind.FREE_TEXT).topic_id
    web_db.commit()
    for _ in range(2):
        card_maker.queue(LLMError("It is down."))
    answer_checker.queue(CORRECT)

    topic_page = client.post(f"/topics/{topic_id}/notes", data={"pasted_text": STOIC_NOTES}).text

    assert "No cards made" in topic_page
    assert "There is a problem with the model that makes the cards. It is down." in topic_page
    answer_page = start_quiz(client).tap("Check my answer", answer_text="Our own judgements")
    assert "Well put." in answer_page.text
