"""One model makes the cards and another checks the answers: each is asked only for its own work."""

import pytest
from fastapi.testclient import TestClient

from quiz.config import Settings
from quiz.llm.fake import FakeProvider
from quiz.question_types.compare_topics import COMPARISON_PROMPT
from quiz.question_types.kinds import Kind
from tests.factories import make_example_card, make_source, make_topic
from tests.quiz_page import start_quiz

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


def test_claude_without_a_key_as_card_maker_leaves_the_quiz_working(tmp_path):
    from quiz.web.app import create_app

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'no-key.db'}",
        llm_provider="mock",
        cards_provider="anthropic",
        anthropic_api_key="",
    )
    app = create_app(settings=settings, run_jobs_in_background=False)
    client = TestClient(app)
    with app.state.session_factory() as db:
        topic_id = make_example_card(db, Kind.FREE_TEXT).topic_id
        db.commit()

    topic_page = client.post(f"/topics/{topic_id}/notes", data={"pasted_text": STOIC_NOTES}).text

    assert "No cards made" in topic_page
    problem = (
        "There is a problem with the model that makes the cards. The key for Claude is not set. "
        "Add it to the settings of the app as ANTHROPIC_API_KEY, then restart the app. "
        "Then press “Regenerate cards” to make the cards after all."
    )
    assert problem in topic_page
    answer_page = start_quiz(client).tap("Check my answer", answer_text="Our own judgements")
    assert "Mock grade" in answer_page.text
