import html
import json
import re
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from quiz.models import ModelRole, Preferences, TokenCount
from quiz.preferences import COLOR_SCHEMES
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import KIND_LABELS
from quiz.web.helpers import answer_checker_for, card_maker_for
from quiz.web.routes.settings_page import describe_llm, describe_tokens, what_leaves_the_home
from tests.factories import make_ai_chosen_card, make_example_card, make_source, make_topic
from tests.llm_settings import (
    CLAUDE_CHECKS_ANSWERS,
    CLAUDE_FOR_BOTH,
    CLAUDE_MAKES_CARDS,
    MOCK_CHECKS_ANSWERS,
    MOCK_FOR_BOTH,
    MOCK_MAKES_CARDS,
    OPENAI_CHECKS_ANSWERS,
    OPENAI_FOR_BOTH,
    OPENAI_MAKES_CARDS,
    llm_settings,
)
from tests.progress_page import visible_text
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


def test_ai_chosen_questions_are_on_at_first_and_say_what_they_are(client):
    page = client.get("/settings").text

    assert ticked(page, "ai_chosen") == ["on"]
    assert (
        "AI-chosen questions Facts from the internet that your questions don't cover yet. You ask for "
        "them with a button on the page of a topic. They can be wrong. When this is off, the button does "
        "not work, and the ones you have are not asked until you switch it on again. Off also stops "
        "looking up years for a timeline, and asking timeline questions that have such years. Colours"
    ) in visible_text(page)


def test_ai_chosen_questions_that_are_switched_off_are_not_asked_until_they_are_on_again(client, web_db):
    make_ai_chosen_card(web_db, make_source(web_db, make_topic(web_db)))
    add_cards(web_db, Kind.MULTIPLE_CHOICE)
    form = {"questions_per_day": "10", "kinds": ALL_KINDS, "color_scheme": "violet"}

    # A browser leaves an unticked checkbox out of the form.
    saved_page = client.post("/settings", data=form).text

    assert ticked(saved_page, "ai_chosen") == []
    assert ticked(client.get("/settings").text, "ai_chosen") == []
    assert visible_text(client.get("/").text).endswith("quiz · 1 card")

    client.post("/settings", data=form | {"ai_chosen": "on"})

    assert ticked(client.get("/settings").text, "ai_chosen") == ["on"]
    assert visible_text(client.get("/").text).endswith("quiz · 2 cards")


@pytest.mark.parametrize(
    ("switch_field", "ticks"), [({}, []), ({"ai_chosen": "on"}, ["on"])], ids=["off", "on"]
)
def test_when_saving_fails_the_switch_for_ai_chosen_questions_stays_as_filled_in(client, switch_field, ticks):
    form = {"questions_per_day": "99", "kinds": ALL_KINDS, "color_scheme": "violet"} | switch_field

    response = client.post("/settings", data=form)

    assert response.status_code == 400
    assert ticked(response.text, "ai_chosen") == ticks
    assert ticked(client.get("/settings").text, "ai_chosen") == ["on"]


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


OLLAMA_LINE = "Ollama at http://ollama.test:11434, with the model gemma4:12b."
CLAUDE_LINE = "Claude, with the model claude-haiku-5-5."
MOCK_LINE = "No LLM, only simple rules to try out the app."
OPENAI_LINE = "OpenAI, with the model gpt-6-luna."

ALL_TOPICS = (
    'This can include notes of all your topics. When you tap "Make timeline questions", the notes of that '
    "topic that were not read for the timeline yet are sent once more."
)
# Only with Claude as card maker, as only then the buttons search the internet.
TAP_SENT = (
    " Then the title of the topic and the names of people and periods without a year, with their kind and "
    "group, are sent to Anthropic, which searches the internet for the years."
    ' When you tap "Generate 5 questions", the title and the questions of that topic are sent to Anthropic '
    "too, which searches the internet with them."
)
NOTES_AND_ANSWERS = "Your notes and the answers you type are sent to {company}. " + ALL_TOPICS
NOTES_SENT = "Your notes are sent to {company} to make the cards. " + ALL_TOPICS
ANSWERS_SENT = (
    "The answers you type are sent to {company}, each with its card and the piece of your notes it was made "
    "from, up to about a page. Some new cards are sent too, each with its quote, to check that the question "
    "is fair."
)
STAY_HOME = " The answers you type stay at home."
ONLY_NOTES = NOTES_SENT + STAY_HOME
ONLY_ANSWERS = ANSWERS_SENT + " The rest of your notes stays at home."


@pytest.mark.parametrize(
    ("changes", "lines"),
    [
        ({}, [OLLAMA_LINE]),
        (CLAUDE_FOR_BOTH, [CLAUDE_LINE]),
        (OPENAI_FOR_BOTH, [OPENAI_LINE]),
        (MOCK_FOR_BOTH, ["None. This is the demo: it makes simple questions and grades by counting words."]),
        (CLAUDE_MAKES_CARDS, [f"Makes the cards: {CLAUDE_LINE}", f"Checks your answers: {OLLAMA_LINE}"]),
        (CLAUDE_CHECKS_ANSWERS, [f"Makes the cards: {OLLAMA_LINE}", f"Checks your answers: {CLAUDE_LINE}"]),
        (OPENAI_CHECKS_ANSWERS, [f"Makes the cards: {OLLAMA_LINE}", f"Checks your answers: {OPENAI_LINE}"]),
        (
            CLAUDE_FOR_BOTH | {"card_llm_model": "claude-opus-5-6"},
            [
                "Makes the cards: Claude, with the model claude-opus-5-6.",
                f"Checks your answers: {CLAUDE_LINE}",
            ],
        ),
        (MOCK_MAKES_CARDS, [f"Makes the cards: {MOCK_LINE}", f"Checks your answers: {OLLAMA_LINE}"]),
    ],
    ids=[
        "Ollama",
        "Claude",
        "OpenAI",
        "mock",
        "Claude makes",
        "Claude checks",
        "OpenAI checks",
        "two Claudes",
        "mock makes",
    ],
)
def test_the_models_are_described(changes, lines):
    assert describe_llm(llm_settings(**changes)) == lines


ANTHROPIC_TEXTS = {"company": "Anthropic"}
OPENAI_TEXTS = {"company": "OpenAI"}


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        # One company has both roles.
        (CLAUDE_FOR_BOTH, NOTES_AND_ANSWERS.format(**ANTHROPIC_TEXTS) + TAP_SENT),
        (OPENAI_FOR_BOTH, NOTES_AND_ANSWERS.format(**OPENAI_TEXTS)),
        (
            CLAUDE_FOR_BOTH | {"card_llm_model": "claude-opus-5-6"},
            NOTES_AND_ANSWERS.format(**ANTHROPIC_TEXTS) + TAP_SENT,
        ),
        # Only the cards are made outside.
        (CLAUDE_MAKES_CARDS, NOTES_SENT.format(**ANTHROPIC_TEXTS) + TAP_SENT + STAY_HOME),
        (OPENAI_MAKES_CARDS, ONLY_NOTES.format(**OPENAI_TEXTS)),
        (
            CLAUDE_MAKES_CARDS | MOCK_CHECKS_ANSWERS,
            NOTES_SENT.format(**ANTHROPIC_TEXTS) + TAP_SENT + STAY_HOME,
        ),
        (OPENAI_MAKES_CARDS | MOCK_CHECKS_ANSWERS, ONLY_NOTES.format(**OPENAI_TEXTS)),
        # Only the answers are checked outside.
        (CLAUDE_CHECKS_ANSWERS, ONLY_ANSWERS.format(**ANTHROPIC_TEXTS)),
        (OPENAI_CHECKS_ANSWERS, ONLY_ANSWERS.format(**OPENAI_TEXTS)),
        (MOCK_MAKES_CARDS | CLAUDE_CHECKS_ANSWERS, ONLY_ANSWERS.format(**ANTHROPIC_TEXTS)),
        (MOCK_MAKES_CARDS | OPENAI_CHECKS_ANSWERS, ONLY_ANSWERS.format(**OPENAI_TEXTS)),
        # Each company has one role.
        (
            CLAUDE_MAKES_CARDS | OPENAI_CHECKS_ANSWERS,
            f"{NOTES_SENT.format(**ANTHROPIC_TEXTS)}{TAP_SENT} {ANSWERS_SENT.format(**OPENAI_TEXTS)}",
        ),
        (
            OPENAI_MAKES_CARDS | CLAUDE_CHECKS_ANSWERS,
            f"{NOTES_SENT.format(**OPENAI_TEXTS)} {ANSWERS_SENT.format(**ANTHROPIC_TEXTS)}",
        ),
        # Everything stays at home.
        ({}, ""),
        (MOCK_FOR_BOTH, ""),
        (MOCK_MAKES_CARDS, ""),
        (MOCK_CHECKS_ANSWERS, ""),
    ],
)
def test_the_page_says_what_leaves_the_home(changes, text):
    assert what_leaves_the_home(llm_settings(**changes)) == text


def test_the_page_shows_both_models_and_what_is_sent_but_no_key(tmp_path):
    from quiz.web.app import create_app

    database_url = f"sqlite:///{tmp_path / 'two.db'}"
    changes = OPENAI_MAKES_CARDS | CLAUDE_CHECKS_ANSWERS
    settings = llm_settings(database_url=database_url, **changes)

    page = TestClient(create_app(settings=settings)).get("/settings").text

    sent = f"{NOTES_SENT.format(**OPENAI_TEXTS)} {ANSWERS_SENT.format(**ANTHROPIC_TEXTS)}"
    for text in [f"Makes the cards: {OPENAI_LINE}", f"Checks your answers: {CLAUDE_LINE}", sent]:
        assert f"<p>{text}</p>" in html.unescape(page)
    assert "secret-key" not in page


def test_the_page_names_no_company_when_nothing_is_sent_out(client):
    page = client.get("/settings").text

    assert "Anthropic" not in page
    assert "OpenAI" not in page


NONE_COUNTED = [
    "Tokens used to make cards: none counted yet.",
    "Tokens used to check answers: none counted yet.",
]
TOKEN_HINT = (
    "A token is a piece of a word: 1,000 of them are about 750 English words. The app's instructions and "
    "the model's thinking count too."
)


def test_before_anything_was_counted_the_page_says_so(client):
    text = visible_text(client.get("/settings").text)

    where = "This is chosen where the app is installed, not on this page."
    assert " ".join([where, *NONE_COUNTED, TOKEN_HINT]) in text


def test_when_saving_fails_the_page_still_shows_the_tokens(client):
    response = client.post("/settings", data={"questions_per_day": "99", "color_scheme": "violet"})

    assert response.status_code == 400
    assert " ".join(NONE_COUNTED) in visible_text(response.text)


def count_of(tokens_read: int, tokens_written: int, since: date) -> TokenCount:
    return TokenCount(tokens_read=tokens_read, tokens_written=tokens_written, since=since)


def test_the_tokens_have_commas_and_the_year_only_when_it_is_another_one():
    counts = {
        ModelRole.CARD_MAKER: count_of(1_212_400, 83_100, date(2026, 12, 30)),
        ModelRole.ANSWER_CHECKER: count_of(950, 0, date(2025, 12, 3)),
    }

    assert describe_tokens(counts, today=date(2026, 12, 31)) == [
        "Tokens used to make cards: 1,212,400 read and 83,100 written since 30 December.",
        "Tokens used to check answers: 950 read and 0 written since 3 December 2025.",
    ]


def test_one_job_can_be_counted_and_the_other_not():
    counts = {ModelRole.ANSWER_CHECKER: count_of(1000, 20, date(2026, 12, 30))}

    assert describe_tokens(counts, today=date(2026, 12, 30)) == [
        "Tokens used to make cards: none counted yet.",
        "Tokens used to check answers: 1,000 read and 20 written since 30 December.",
    ]


def ask(provider, tokens_read: int, tokens_written: int) -> None:
    """One request to an Ollama provider, answered here with these numbers."""
    reply = {
        "message": {"role": "assistant", "content": "{}"},
        "done": True,
        "prompt_eval_count": tokens_read,
        "eval_count": tokens_written,
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=json.dumps(reply)))
    provider.http_client = httpx.Client(transport=transport)
    provider.complete_json("system", "user", {})


def test_with_one_model_for_both_jobs_each_job_is_counted_in_its_own_line(tmp_path):
    from quiz.web.app import create_app

    app = create_app(settings=llm_settings(database_url=f"sqlite:///{tmp_path / 'tokens.db'}"))

    ask(card_maker_for(app), 1200, 340)
    ask(answer_checker_for(app), 56, 7)

    today = date.today()
    since = f"since {today.day} {today:%B}."
    assert (
        f"Tokens used to make cards: 1,200 read and 340 written {since} "
        f"Tokens used to check answers: 56 read and 7 written {since}"
    ) in visible_text(TestClient(app).get("/settings").text)
