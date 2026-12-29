import re

import pytest
from fastapi.testclient import TestClient

from quiz.config import Settings
from quiz.models import Preferences
from quiz.preferences import COLOR_SCHEMES
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import KIND_LABELS
from quiz.web.routes.settings_page import describe_llm, what_anthropic_gets
from tests.factories import make_example_card
from tests.quiz_page import start_quiz

ALL_KINDS = list(KIND_LABELS)


def add_cards(web_db, *kinds: str) -> None:
    for kind in kinds:
        make_example_card(web_db, kind)
    web_db.commit()


def ticked(page: str, name: str) -> list[str]:
    """The values of the ticked checkboxes or radio buttons of this name."""
    return re.findall(rf'name="{name}" value="(\w+)" checked', page)


def scheme_of(page: str) -> str:
    """The colour scheme the whole page is shown in."""
    return re.search(r'<html lang="en" data-scheme="(\w+)">', page).group(1)


def test_the_menu_leads_to_a_page_with_the_standard_settings(client):
    assert 'href="/settings"' in client.get("/").text

    page = client.get("/settings").text
    assert 'value="10"' in page
    assert ticked(page, "kinds") == ALL_KINDS
    assert "Your settings are saved" not in page


def test_the_page_says_where_the_llm_is_chosen_without_naming_a_file(client):
    """The app is installed in different ways, and not every one of them has these files."""
    page = client.get("/settings").text

    assert "This is chosen where the app is installed, not on this page." in page
    for file_name in [".env", "docs/", ".md"]:
        assert file_name not in page


def test_saved_settings_are_shown_again(client):
    chosen_kinds = [kind for kind in ALL_KINDS if kind != Kind.DEFEND_VIEW]
    response = client.post(
        "/settings", data={"questions_per_day": "7", "kinds": chosen_kinds, "color_scheme": "violet"}
    )

    assert "Your settings are saved" in response.text
    page = client.get("/settings").text
    assert 'value="7"' in page
    assert ticked(page, "kinds") == chosen_kinds
    assert f'value="{Kind.DEFEND_VIEW}" >' in page


def test_the_quiz_has_the_chosen_number_of_questions(client, web_db):
    add_cards(web_db, *[Kind.FREE_TEXT] * 5)
    client.post("/settings", data={"questions_per_day": "3", "kinds": ALL_KINDS, "color_scheme": "violet"})

    assert "3 cards" in client.get("/").text
    assert "Card 1 of 3" in start_quiz(client).text


def test_a_type_that_is_switched_off_is_not_asked_until_it_is_on_again(client, web_db):
    add_cards(web_db, Kind.FREE_TEXT, Kind.MULTIPLE_CHOICE, Kind.DEFEND_VIEW)

    client.post(
        "/settings",
        data={"questions_per_day": "10", "kinds": [Kind.MULTIPLE_CHOICE], "color_scheme": "violet"},
    )
    assert "1 card" in client.get("/").text

    client.post("/settings", data={"questions_per_day": "10", "kinds": ALL_KINDS, "color_scheme": "violet"})
    assert "3 cards" in client.get("/").text

    client.post(
        "/settings",
        data={"questions_per_day": "10", "kinds": [Kind.MULTIPLE_CHOICE], "color_scheme": "violet"},
    )
    assert "Our judgements" in start_quiz(client).text


def test_a_quiz_that_was_started_keeps_its_questions(client, web_db):
    add_cards(web_db, *[Kind.FREE_TEXT] * 5)
    start_quiz(client)

    client.post(
        "/settings",
        data={"questions_per_day": "2", "kinds": [Kind.MULTIPLE_CHOICE], "color_scheme": "violet"},
    )

    assert "Card 1 of 5" in client.get("/quiz").text


@pytest.mark.parametrize(
    ("form", "problem"),
    [
        ({"questions_per_day": "99", "kinds": [Kind.FREE_TEXT], "color_scheme": "violet"}, "from 1 to 50"),
        ({"questions_per_day": "8", "color_scheme": "violet"}, "at least one question type"),
    ],
)
def test_a_problem_is_shown_and_what_was_filled_in_stays(client, form, problem):
    response = client.post("/settings", data=form)

    assert response.status_code == 400
    assert problem in response.text
    assert f'value="{form["questions_per_day"]}"' in response.text
    assert ticked(response.text, "kinds") == form.get("kinds", [])
    assert 'value="10"' in client.get("/settings").text


def test_without_a_choice_the_colours_are_violet(client):
    page = client.get("/settings").text

    assert ticked(page, "color_scheme") == ["violet"]
    assert scheme_of(page) == "violet"


def test_every_colour_scheme_can_be_chosen_by_name_and_has_a_swatch(client):
    page = client.get("/settings").text

    assert list(COLOR_SCHEMES.values()) == ["Violet", "Ocean", "Graphite", "Night"]
    for scheme, name in COLOR_SCHEMES.items():
        assert re.search(rf'value="{scheme}"[^>]*>\s*{name}\s', page)
        assert f'<span class="swatch" data-scheme="{scheme}"' in page


@pytest.mark.parametrize("scheme", COLOR_SCHEMES)
def test_the_chosen_colour_scheme_is_saved_and_shown(client, scheme):
    form = {"questions_per_day": "10", "kinds": ALL_KINDS, "color_scheme": scheme}

    saved_page = client.post("/settings", data=form).text

    assert "Your settings are saved" in saved_page
    for page in (saved_page, client.get("/settings").text):
        assert ticked(page, "color_scheme") == [scheme]
        assert scheme_of(page) == scheme


def test_when_saving_fails_the_chosen_colour_scheme_stays_filled_in(client):
    form = {"questions_per_day": "99", "kinds": ALL_KINDS, "color_scheme": "night"}

    response = client.post("/settings", data=form)

    assert response.status_code == 400
    assert ticked(response.text, "color_scheme") == ["night"]
    # Nothing was saved, so the page itself keeps its colours.
    assert scheme_of(response.text) == "violet"


@pytest.mark.parametrize(
    "color_field",
    [{}, {"color_scheme": ""}, {"color_scheme": "pink"}],
    ids=["missing", "empty", "unknown"],
)
def test_a_save_without_a_known_colour_scheme_is_refused(client, color_field):
    client.post("/settings", data={"questions_per_day": "10", "kinds": ALL_KINDS, "color_scheme": "ocean"})

    form = {"questions_per_day": "5", "kinds": ALL_KINDS} | color_field
    response = client.post("/settings", data=form)

    assert response.status_code == 400
    assert "Choose one of the colour schemes." in response.text
    # The saved one is ticked, so that pressing Save again just works.
    assert ticked(response.text, "color_scheme") == ["ocean"]
    page = client.get("/settings").text
    assert 'value="10"' in page
    assert scheme_of(page) == "ocean"


def test_an_unknown_colour_scheme_in_the_database_shows_violet(client, web_db):
    web_db.add(Preferences(id=1, questions_per_day=7, switched_off_kinds=[], color_scheme="pink"))
    web_db.commit()

    assert scheme_of(client.get("/").text) == "violet"
    page = client.get("/settings").text
    assert ticked(page, "color_scheme") == ["violet"]
    assert 'value="7"' in page


OLLAMA_LINE = "Ollama at http://ollama.test:11434, with the model qwen3:8b."
CLAUDE_LINE = "Claude, with the model claude-haiku-5-5."
MOCK_LINE = "No LLM, only simple rules to try out the app."
NOTES_AND_ANSWERS = (
    "Your notes and the answers you type are sent to Anthropic. This can include notes of all your topics."
)
ONLY_NOTES = (
    "Your notes are sent to Anthropic to make the cards. This can include notes of all your topics. "
    "The answers you type stay at home."
)
ONLY_ANSWERS = (
    "The answers you type are sent to Anthropic, each with its card and the piece of your notes it was made "
    "from, up to about a page. The rest of your notes stays at home."
)


def llm_settings(**changes: str) -> Settings:
    """Ollama for both roles, unless changed. Everything is given, so that no environment variable counts."""
    values = {
        "llm_provider": "ollama",
        "ollama_url": "http://ollama.test:11434",
        "ollama_model": "qwen3:8b",
        "anthropic_api_key": "secret-key",
        "anthropic_model": "claude-haiku-5-5",
        "cards_provider": "",
        "cards_model": "",
        "cards_ollama_url": "",
    }
    return Settings(_env_file=None, **values | changes)


@pytest.mark.parametrize(
    ("changes", "lines", "sent_to_anthropic"),
    [
        ({}, [OLLAMA_LINE], ""),
        ({"llm_provider": "anthropic"}, [CLAUDE_LINE], NOTES_AND_ANSWERS),
        (
            {"llm_provider": "mock"},
            ["None. This is the demo: it makes simple questions and grades by counting words."],
            "",
        ),
        (
            {"cards_provider": "anthropic"},
            [f"Makes the cards: {CLAUDE_LINE}", f"Checks your answers: {OLLAMA_LINE}"],
            ONLY_NOTES,
        ),
        (
            {"llm_provider": "anthropic", "cards_provider": "ollama"},
            [f"Makes the cards: {OLLAMA_LINE}", f"Checks your answers: {CLAUDE_LINE}"],
            ONLY_ANSWERS,
        ),
        (
            {"llm_provider": "anthropic", "cards_model": "claude-opus-5-6"},
            [
                "Makes the cards: Claude, with the model claude-opus-5-6.",
                f"Checks your answers: {CLAUDE_LINE}",
            ],
            NOTES_AND_ANSWERS,
        ),
        (
            {"cards_provider": "mock"},
            [f"Makes the cards: {MOCK_LINE}", f"Checks your answers: {OLLAMA_LINE}"],
            "",
        ),
    ],
    ids=["Ollama", "Claude", "mock", "Claude makes", "Claude checks", "two Claudes", "mock makes"],
)
def test_the_models_are_described(changes, lines, sent_to_anthropic):
    settings = llm_settings(**changes)

    assert describe_llm(settings) == lines
    assert what_anthropic_gets(settings) == sent_to_anthropic


def test_the_page_shows_both_models_and_what_is_sent_but_not_the_key(tmp_path):
    from quiz.web.app import create_app

    database_url = f"sqlite:///{tmp_path / 'two.db'}"
    settings = llm_settings(database_url=database_url, cards_provider="anthropic")

    page = TestClient(create_app(settings=settings)).get("/settings").text

    for text in [f"Makes the cards: {CLAUDE_LINE}", f"Checks your answers: {OLLAMA_LINE}", ONLY_NOTES]:
        assert f"<p>{text}</p>" in page
    assert "secret-key" not in page


def test_the_page_says_nothing_about_anthropic_without_claude(client):
    assert "Anthropic" not in client.get("/settings").text
