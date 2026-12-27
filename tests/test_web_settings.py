import pytest

from quiz.config import Settings
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import KIND_LABELS
from quiz.web.routes.settings_page import describe_llm
from tests.factories import make_example_card
from tests.quiz_page import start_quiz

ALL_KINDS = list(KIND_LABELS)


def add_cards(web_db, *kinds: str) -> None:
    for kind in kinds:
        make_example_card(web_db, kind)
    web_db.commit()


def test_the_menu_leads_to_a_page_with_the_standard_settings(client):
    assert 'href="/settings"' in client.get("/").text

    page = client.get("/settings").text
    assert 'value="10"' in page
    assert page.count("checked") == len(ALL_KINDS)
    assert "Your settings are saved" not in page


def test_saved_settings_are_shown_again(client):
    chosen_kinds = [kind for kind in ALL_KINDS if kind != Kind.DEFEND_VIEW]
    response = client.post("/settings", data={"questions_per_day": "7", "kinds": chosen_kinds})

    assert "Your settings are saved" in response.text
    page = client.get("/settings").text
    assert 'value="7"' in page
    assert page.count("checked") == len(ALL_KINDS) - 1
    assert f'value="{Kind.DEFEND_VIEW}" >' in page


def test_the_quiz_has_the_chosen_number_of_questions(client, web_db):
    add_cards(web_db, *[Kind.FREE_TEXT] * 5)
    client.post("/settings", data={"questions_per_day": "3", "kinds": ALL_KINDS})

    assert "3 cards" in client.get("/").text
    assert "Card 1 of 3" in start_quiz(client).text


def test_a_type_that_is_switched_off_is_not_asked_until_it_is_on_again(client, web_db):
    add_cards(web_db, Kind.FREE_TEXT, Kind.MULTIPLE_CHOICE, Kind.DEFEND_VIEW)

    client.post("/settings", data={"questions_per_day": "10", "kinds": [Kind.MULTIPLE_CHOICE]})
    assert "1 card" in client.get("/").text

    client.post("/settings", data={"questions_per_day": "10", "kinds": ALL_KINDS})
    assert "3 cards" in client.get("/").text

    client.post("/settings", data={"questions_per_day": "10", "kinds": [Kind.MULTIPLE_CHOICE]})
    assert "Our judgements" in start_quiz(client).text


def test_a_quiz_that_was_started_keeps_its_questions(client, web_db):
    add_cards(web_db, *[Kind.FREE_TEXT] * 5)
    start_quiz(client)

    client.post("/settings", data={"questions_per_day": "2", "kinds": [Kind.MULTIPLE_CHOICE]})

    assert "Card 1 of 5" in client.get("/quiz").text


@pytest.mark.parametrize(
    ("form", "problem"),
    [
        ({"questions_per_day": "99", "kinds": [Kind.FREE_TEXT]}, "from 1 to 50"),
        ({"questions_per_day": "8"}, "at least one question type"),
    ],
)
def test_a_problem_is_shown_and_what_was_filled_in_stays(client, form, problem):
    response = client.post("/settings", data=form)

    assert response.status_code == 400
    assert problem in response.text
    assert f'value="{form["questions_per_day"]}"' in response.text
    assert response.text.count("checked") == len(form.get("kinds", []))
    assert 'value="10"' in client.get("/settings").text


def test_the_llm_is_described_without_the_api_key():
    ollama = Settings(llm_provider="ollama", ollama_url="http://ollama.test:11434", ollama_model="qwen3:8b")
    claude = Settings(
        llm_provider="anthropic", anthropic_api_key="secret", anthropic_model="claude-haiku-5-5"
    )

    assert describe_llm(ollama) == "Ollama at http://ollama.test:11434, with the model qwen3:8b."
    assert describe_llm(claude) == "Claude, with the model claude-haiku-5-5."
    assert "demo" in describe_llm(Settings(llm_provider="mock"))
