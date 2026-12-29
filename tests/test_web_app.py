import re

import pytest
from jinja2 import UndefinedError

from quiz.config import Settings
from quiz.question_types.kinds import Kind
from quiz.web.helpers import STATIC_DIR, file_version, templates
from tests.factories import make_example_card
from tests.llm_settings import remove_llm_variables


@pytest.mark.parametrize("url", ["/", "/topics", "/topics/1", "/quiz", "/history", "/settings"])
def test_pages_load_nothing_from_the_internet(client, web_db, url):
    """At home the app must also work when the internet is down."""
    make_example_card(web_db, Kind.FREE_TEXT)
    web_db.commit()
    client.post("/quiz/start")

    page = client.get(url, follow_redirects=False)
    assert page.status_code == 200
    loaded_files = re.findall(r'<(?:script|link|img)[^>]*(?:src|href)="([^"]+)"', page.text)

    assert any("htmx" in file for file in loaded_files)
    for file in loaded_files:
        assert file.startswith("/static/")
        assert client.get(file).status_code == 200


@pytest.mark.parametrize("url", ["/", "/topics", "/topics/1", "/quiz", "/history", "/settings"])
def test_every_page_is_titled_with_the_name_of_the_app(client, web_db, url):
    make_example_card(web_db, Kind.FREE_TEXT)
    web_db.commit()
    client.post("/quiz/start")

    page = client.get(url).text

    assert re.search(r"<title>(.+ &middot; )?Daily Recall</title>", page)
    assert '<a class="brand" href="/">Daily Recall</a>' in page
    assert client.app.title == "Daily Recall"


@pytest.mark.parametrize("url", ["/", "/topics", "/topics/1", "/quiz", "/history", "/settings"])
def test_every_page_has_the_chosen_colour_scheme(client, web_db, url):
    make_example_card(web_db, Kind.FREE_TEXT)
    web_db.commit()
    client.post("/settings", data={"questions_per_day": "10", "kinds": list(Kind), "color_scheme": "night"})
    client.post("/quiz/start")

    page = client.get(url).text

    assert '<html lang="en" data-scheme="night">' in page


def test_the_style_sheet_is_linked_with_its_version(client):
    """With the same address as before an update, a browser would go on with its old copy."""
    style_sheet = STATIC_DIR / "style.css"

    page = client.get("/").text
    address = re.search(r'<link rel="stylesheet" href="([^"]+)"', page).group(1)

    assert address == f"/static/style.css?v={file_version(style_sheet)}"
    assert client.get(address).text == style_sheet.read_text()


def test_another_content_gives_another_version(tmp_path):
    file = tmp_path / "style.css"
    file.write_text("body { color: black }")
    old_version = file_version(file)

    file.write_text("body { color: white }")

    assert file_version(file) != old_version


def test_a_name_that_does_not_exist_is_an_error_in_a_template():
    """Otherwise a misspelled name is only an empty spot on the page."""
    template = templates.env.from_string("{{ min_question }}")

    with pytest.raises(UndefinedError, match="min_question"):
        template.render(min_questions=1)


def test_old_names_next_to_complete_settings_do_not_stop_the_app(tmp_path, monkeypatch):
    """An .env can still name what the app had once."""
    remove_llm_variables(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "APP_PASSWORD=made-up\nLLM_PROVIDER=anthropic\nOLLAMA_MODEL=made-up-model\n"
        "CARDS_PROVIDER=anthropic\nCARD_LLM_PROVIDER=mock\nANSWER_LLM_PROVIDER=mock\n"
    )

    settings = Settings(_env_file=env_file)

    assert not settings.uses_two_models()
    assert settings.answer_checker().provider == "mock"
