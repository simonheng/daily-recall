"""For tests of the parts of a page that ask for their own updates: while cards are being made, and when the
cards of a topic changed or are searched.

The tests can't run HTMX, so asking for an update also checks what HTMX needs to put the answer in place.
"""

import html
import json
import re

from fastapi.testclient import TestClient
from httpx import Response


def update_urls(page: str) -> list[str]:
    """The addresses this page asks for updates."""
    return [html.unescape(url) for url in re.findall(r'hx-get="([^"]*/progress[^"]*)"', page)]


def ask_for_update(client: TestClient, page: str, last_update: str = "") -> Response:
    """What HTMX does a few seconds after the page arrived, or after `last_update` of that page."""
    showing = last_update or page
    (url,) = update_urls(showing)
    (polling_tag,) = re.findall(r'<[^>]*hx-get="[^"]*/progress[^>]*>', showing)
    assert 'hx-swap="outerHTML"' in polling_tag, "The update must take the place of what asked for it."

    response = client.get(url, headers={"HX-Request": "true"})
    assert_has_places(page, response.text)
    return response


def says_cards_changed(response: Response) -> bool:
    """Whether the answer tells the search fields of the topic page to ask for their lists again."""
    header = response.headers.get("HX-Trigger", "null")
    return json.loads(header) == {"cards-changed": {"target": "body"}}


def ask_for_card_lists(client: TestClient, topic_id: int, search: str = "", section: str = "notes") -> str:
    """What the search field of a section of cards on the topic page asks for, with `search` in it."""
    page = client.get(f"/topics/{topic_id}").text
    response = client.get(f"/topics/{topic_id}/cards/{section}", params={"search": search})
    assert response.status_code == 200
    assert_has_places(page, response.text)
    return response.text


def assert_has_places(page: str, update: str) -> None:
    """The parts of an update that go to a place of their own find it on the page."""
    for tag in re.findall(r"<[^>]*hx-swap-oob[^>]*>", update):
        element_id = re.search(r'\bid="([^"]+)"', tag).group(1)
        assert f'id="{element_id}"' in page, f"The page has no place for {element_id!r}."


def visible_text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", page)).split())
