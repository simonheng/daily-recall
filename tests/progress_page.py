"""For tests that read the topic page and its parts, also those that ask for their own updates: while cards
are being made, and when the cards of a topic changed or are searched. Also for tests that add notes with
the form on that page.

The tests can't run HTMX, so asking for an update also checks what HTMX needs to put the answer in place.
"""

import html
import json
import re
from collections import defaultdict
from html.parser import HTMLParser

from fastapi.testclient import TestClient
from httpx import Response


class ElementReader(HTMLParser):
    """Finds the elements with one id, and where they start and end in the source of the page."""

    def __init__(self, page: str, element_id: str):
        super().__init__()
        self.page = page
        self.element_id = element_id
        self.line_starts = [0, *(newline.end() for newline in re.finditer("\n", page))]
        # Per name of tag, one entry for each open element: where it starts if it is looked for, else None.
        self.open_starts: dict[str, list[int | None]] = defaultdict(list)
        self.found = 0
        self.source = ""
        self.feed(page)

    def here(self) -> int:
        line, column = self.getpos()
        return self.line_starts[line - 1] + column

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        is_wanted = dict(attrs).get("id") == self.element_id
        self.found += is_wanted
        self.open_starts[tag].append(self.here() if is_wanted else None)

    def handle_endtag(self, tag: str) -> None:
        start = self.open_starts[tag].pop() if self.open_starts[tag] else None
        if start is not None:
            self.source = self.page[start : self.page.index(">", self.here()) + 1]


def part_of(page: str, element_id: str) -> str:
    """The source of the element with this id, from its start tag to its end tag."""
    reader = ElementReader(page, element_id)
    assert reader.found == 1, f"The page has {reader.found} elements with the id {element_id!r}, not one."
    assert reader.source, f"The element with the id {element_id!r} has no end tag."
    return reader.source


def topic_page(client: TestClient, topic_id: int) -> str:
    response = client.get(f"/topics/{topic_id}")
    assert response.status_code == 200
    return response.text


def send_notes(client: TestClient, topic_id: int, text: str = "", files: dict | None = None) -> str:
    """What the form "Add notes" does with notes it can use. Returns the page it leads to."""
    response = client.post(
        f"/topics/{topic_id}/notes",
        data={"pasted_text": text},
        files=files,
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    url = response.headers["HX-Redirect"]
    assert url.startswith(f"/topics/{topic_id}?added=")
    page = client.get(url)
    assert page.status_code == 200
    return page.text


def is_grey(page: str, panel_id: str) -> bool:
    """Whether the button of this panel is grey. A grey one is tied to the reason next to it."""
    panel = part_of(page, panel_id)
    (button,) = re.findall(r"<button[^>]*>", panel)
    is_disabled = re.search(r"\sdisabled[\s>]", button) is not None
    assert is_disabled == (f'aria-describedby="{panel_id}-why"' in button)
    if is_disabled:
        # Fails when the reason is not there.
        part_of(panel, f"{panel_id}-why")
    return is_disabled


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
    page = topic_page(client, topic_id)
    response = client.get(f"/topics/{topic_id}/cards/{section}", params={"search": search})
    assert response.status_code == 200
    assert_has_places(page, response.text)
    return response.text


def assert_has_places(page: str, update: str) -> None:
    """The parts of an update that go to a place of their own find it on the page."""
    for tag in re.findall(r"<[^>]*hx-swap-oob[^>]*>", update):
        element_id = re.search(r'\bid="([^"]+)"', tag).group(1)
        assert f'id="{element_id}"' in page, f"The page has no place for {element_id!r}."


def left_out_panel(page: str) -> str:
    """The text of the folded panel with the left-out cards."""
    return visible_text(part_of(page, "left-out"))


def visible_text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", page)).split())
