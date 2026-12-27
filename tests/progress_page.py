"""For tests of the parts of a page that ask for their own updates while cards are being made.

The tests can't run HTMX, so asking for an update also checks what HTMX needs to put the answer in place.
"""

import html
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
    for tag in re.findall(r"<[^>]*hx-swap-oob[^>]*>", response.text):
        element_id = re.search(r'\bid="([^"]+)"', tag).group(1)
        assert f'id="{element_id}"' in page, f"The page has no place for {element_id!r}."
    return response


def visible_text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", page)).split())
