"""Changes that another website asks for are refused. See quiz/web/other_websites.py.

The app under test is at http://testserver, so that is its own Origin and Host.
"""

import asyncio
import re

import pytest
from fastapi.routing import iter_route_contexts
from sqlalchemy import func, select

from quiz.models import NoteSource, Topic
from quiz.preferences import load_preferences
from quiz.question_types.kinds import Kind
from tests.factories import make_example_card, make_topic
from tests.quiz_page import start_quiz

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MESSAGE = (
    "This request came from another website, so nothing was changed. Open Daily Recall itself and try again."
)
OWN = {"Origin": "http://testserver"}
FOREIGN = {"Origin": "http://harmful.example"}


def assert_refused(response) -> None:
    assert response.status_code == 403
    assert MESSAGE in " ".join(response.text.split())


def add_a_topic(client, headers: dict[str, str]):
    return client.post("/topics", data={"title": "Meditations"}, headers=headers, follow_redirects=False)


def topic_count(web_db) -> int:
    web_db.rollback()
    return web_db.scalar(select(func.count(Topic.id)))


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "same-origin"},
        {"Sec-Fetch-Site": "none"},
        # Sec-Fetch-Site decides when it is there.
        {"Sec-Fetch-Site": "same-origin", "Origin": "https://behind.a.proxy", "Host": "app:8000"},
        {"Origin": "http://testserver"},
        {"Origin": "http://192.168.1.20:8000", "Host": "192.168.1.20:8000"},
        {"Origin": "http://[fd00::20]:8000", "Host": "[fd00::20]:8000"},
        {"Origin": "http://My-Server.local:8000", "Host": "my-server.LOCAL:8000"},
        {"Origin": "http://testserver:80", "Host": "testserver"},
        {"Origin": "http://testserver", "Host": "testserver:80"},
        {"Origin": "https://testserver", "Host": "testserver:443"},
        {"Origin": "https://testserver:443", "Host": "testserver"},
        # A proxy that ends https passes the request on as http.
        {"Origin": "https://recall.example", "Host": "recall.example"},
        # Not a browser.
        {},
    ],
    ids=str,
)
def test_a_change_from_the_app_itself_or_from_a_script_is_allowed(client, web_db, headers):
    response = add_a_topic(client, headers)

    assert response.status_code == 303
    assert topic_count(web_db) == 1


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        # Another port on the same machine is another site.
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": ""},
        {"Sec-Fetch-Site": "cross-site", "Origin": "http://testserver"},
        {"Origin": "http://harmful.example"},
        {"Origin": "http://testserver:8123"},
        {"Origin": "http://testserver", "Host": "testserver:8000"},
        {"Origin": "https://testserver", "Host": "testserver:80"},
        {"Origin": "http://testserver:443"},
        {"Origin": "http://testserver.harmful.example"},
        {"Origin": "null"},
        {"Origin": ""},
        {"Origin": "testserver"},
        {"Origin": "http://testserver:port"},
        {"Origin": "http://[testserver"},
        {"Origin": "null", "Host": ""},
    ],
    ids=str,
)
def test_a_change_from_elsewhere_is_refused(client, web_db, headers):
    response = add_a_topic(client, headers)

    assert_refused(response)
    assert topic_count(web_db) == 0


@pytest.mark.parametrize("method", sorted(SAFE_METHODS))
def test_reading_is_allowed_from_anywhere(client, method):
    """A dashboard on another site shows the app in an iframe."""
    response = client.request(method, "/", headers={**FOREIGN, "Sec-Fetch-Site": "cross-site"})

    assert response.status_code != 403


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_every_method_that_can_change_something_is_checked(client, method):
    assert_refused(client.request(method, "/anything", headers=FOREIGN))


def test_every_route_that_can_change_something_refuses_another_website(client, web_app):
    changing_requests = [
        (method, re.sub(r"\{[^}]+\}", "1", route.path))
        for route in iter_route_contexts(web_app.routes)
        for method in sorted((route.methods or set()) - SAFE_METHODS)
    ]
    # So that an empty list, after a change in FastAPI, does not pass.
    assert ("POST", "/topics/1/delete") in changing_requests
    assert ("POST", "/settings/restore/confirm") in changing_requests

    for method, path in changing_requests:
        response = client.request(method, path, headers=FOREIGN)
        assert response.status_code == 403, f"{method} {path}"


def test_the_refusal_is_a_page(client):
    client.post("/settings", data={"questions_per_day": "10", "kinds": list(Kind), "color_scheme": "night"})

    response = add_a_topic(client, FOREIGN)

    assert response.headers["content-type"].startswith("text/html")
    assert '<html lang="en" data-scheme="night">' in response.text
    assert "<h1>Nothing was changed</h1>" in response.text
    assert '<a class="brand" href="/">Daily Recall</a>' in response.text


def test_nothing_of_a_refused_upload_is_read(web_app):
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/settings/restore",
        "raw_path": b"/settings/restore",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"origin", b"http://harmful.example"),
            (b"content-type", b"multipart/form-data; boundary=x"),
        ],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }
    sent = []

    async def receive():
        raise AssertionError("The body was read.")

    async def send(message):
        sent.append(message)

    asyncio.run(web_app(scope, receive, send))

    assert sent[0]["status"] == 403


# --- The forms of the app ----------------------------------------------------------------------------------


def test_deleting_a_topic(client, web_db):
    topic = make_topic(web_db)
    web_db.commit()
    url = f"/topics/{topic.id}/delete"

    assert_refused(client.post(url, headers=FOREIGN))
    assert topic_count(web_db) == 1

    assert client.post(url, headers=OWN).headers["HX-Redirect"] == "/topics"
    assert topic_count(web_db) == 0


def test_saving_the_settings(client, web_db):
    data = {"questions_per_day": "7", "kinds": list(Kind), "color_scheme": "night"}
    before = load_preferences(web_db).questions_per_day

    assert_refused(client.post("/settings", data=data, headers=FOREIGN))
    web_db.rollback()
    assert load_preferences(web_db).questions_per_day == before

    client.post("/settings", data=data, headers=OWN)
    web_db.rollback()
    assert load_preferences(web_db).questions_per_day == 7


def test_answering_in_the_quiz(client, web_db, saved_reviews):
    make_example_card(web_db, Kind.MULTIPLE_CHOICE)
    web_db.commit()
    question = start_quiz(client)
    button = question.find_button("Our judgements")
    data = question.form_data(button)

    assert_refused(client.post("/quiz/choose", data=data, headers={**FOREIGN, "HX-Request": "true"}))
    assert saved_reviews() == []

    assert client.post("/quiz/choose", data=data, headers={**OWN, "HX-Request": "true"}).status_code == 200
    assert len(saved_reviews()) == 1


def test_uploading_notes(client, web_db):
    topic = make_topic(web_db)
    web_db.commit()

    def upload(headers: dict[str, str]):
        files = {"notes_file": ("notes.txt", b"Zeno founded the Stoa.")}
        return client.post(f"/topics/{topic.id}/notes", files=files, headers=headers, follow_redirects=False)

    def note_count() -> int:
        web_db.rollback()
        return web_db.scalar(select(func.count(NoteSource.id)))

    assert_refused(upload(FOREIGN))
    assert note_count() == 0

    assert upload(OWN).status_code == 200
    assert note_count() == 1


def test_restoring_a_backup(client, web_db):
    make_topic(web_db)
    web_db.commit()
    backup_file = {"backup_file": ("backup.db", client.get("/settings/backup").content)}
    web_db.query(Topic).delete()
    web_db.commit()

    assert_refused(client.post("/settings/restore", files=backup_file, headers=FOREIGN))
    page = client.post("/settings/restore", files=backup_file, headers=OWN)
    token = re.search(r'name="token" value="([^"]+)"', page.text).group(1)

    def confirm(headers: dict[str, str]):
        data = {"token": token}
        return client.post("/settings/restore/confirm", data=data, headers=headers, follow_redirects=False)

    assert_refused(confirm(FOREIGN))
    assert topic_count(web_db) == 0

    assert confirm(OWN).status_code == 303
    assert topic_count(web_db) == 1
