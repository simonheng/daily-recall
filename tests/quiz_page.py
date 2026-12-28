"""The quiz as the user sees it, for tests that go through a question from start to finish.

A test reads the visible text, chooses radio buttons and taps buttons by their label. The form fields around a
button are sent along like HTMX does, so these tests also check that every page offers the right next steps.
"""

from dataclasses import dataclass, field
from html.parser import HTMLParser

from fastapi.testclient import TestClient
from httpx import Response


@dataclass
class Form:
    url: str
    # (name, value) of the hidden fields, in order.
    hidden_fields: list[tuple[str, str]] = field(default_factory=list)
    radios: list["Radio"] = field(default_factory=list)


@dataclass
class Radio:
    attributes: dict[str, str]
    is_checked: bool
    # The text of the <label> around it.
    label: str = ""


@dataclass
class Button:
    attributes: dict[str, str]
    form: Form | None
    label: str = ""


class PageReader(HTMLParser):
    """Collects the visible text, the forms, the buttons and the radio buttons of a page."""

    def __init__(self, html: str):
        super().__init__()
        self.text_parts: list[str] = []
        self.buttons: list[Button] = []
        self.radios: list[Radio] = []
        self.open_radio: Radio | None = None
        self.open_form: Form | None = None
        self.open_button: Button | None = None
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in attrs}
        if tag == "form":
            self.open_form = Form(url=attributes.get("hx-post") or attributes.get("action", ""))
        elif tag == "input" and attributes.get("type") == "hidden":
            self.open_form.hidden_fields.append((attributes["name"], attributes["value"]))
        elif tag == "input" and attributes.get("type") == "radio":
            self.open_radio = Radio(attributes=attributes, is_checked="checked" in attributes)
            self.open_form.radios.append(self.open_radio)
            self.radios.append(self.open_radio)
        elif tag == "button":
            self.open_button = Button(attributes=attributes, form=self.open_form)
            self.buttons.append(self.open_button)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self.open_form = None
        elif tag == "button":
            self.open_button.label = single_spaced(self.open_button.label)
            self.open_button = None
        elif tag == "label" and self.open_radio is not None:
            self.open_radio.label = single_spaced(self.open_radio.label)
            self.open_radio = None

    def handle_data(self, data: str) -> None:
        self.text_parts.append(data)
        if self.open_button is not None:
            self.open_button.label += data
        if self.open_radio is not None:
            self.open_radio.label += data


def single_spaced(text: str) -> str:
    return " ".join(text.split())


class QuizPage:
    def __init__(self, client: TestClient, response: Response):
        assert response.status_code == 200, response.text
        self.client = client
        self.html = response.text
        self.headers = response.headers
        reader = PageReader(response.text)
        self.text = single_spaced(" ".join(reader.text_parts))
        self.buttons = reader.buttons
        self.radios = reader.radios

    @property
    def labels(self) -> list[str]:
        return [button.label for button in self.buttons]

    @property
    def radio_labels(self) -> list[str]:
        return [radio.label for radio in self.radios]

    @property
    def chosen(self) -> list[str]:
        """The labels of the radio buttons that are selected."""
        return [radio.label for radio in self.radios if radio.is_checked]

    def choose(self, label: str) -> "QuizPage":
        """Select the radio button with this label. Like in a browser, nothing is sent yet."""
        assert label in self.radio_labels, f"No radio button {label!r} among {self.radio_labels}"
        for radio in self.radios:
            radio.is_checked = radio.label == label
        return self

    def rate(self, label: str) -> "QuizPage":
        """Choose a rating and go on."""
        return self.choose(label).tap("Next")

    def tap(self, label: str, value: str | None = None, **typed_fields: str) -> "QuizPage":
        """Tap the button whose label starts with `label`, after typing into the given fields.

        `value` tells buttons with the same label apart.
        """
        button = self.find_button(label, value)
        if "hx-get" in button.attributes:
            return QuizPage(self.client, self.client.get(button.attributes["hx-get"]))

        url = button.attributes.get("hx-post") or button.form.url
        return QuizPage(self.client, self.client.post(url, data=self.form_data(button, typed_fields)))

    def find_button(self, label: str, value: str | None = None) -> Button:
        for button in self.buttons:
            has_value = value is None or button.attributes.get("value") == value
            if button.label.startswith(label) and has_value:
                return button
        raise AssertionError(f"No button {label!r} (value {value}) among {self.labels}")

    def form_data(self, button: Button, typed_fields: dict[str, str] | None = None) -> dict[str, list[str]]:
        """What tapping this button sends."""
        fields = button.form.hidden_fields + list((typed_fields or {}).items())
        fields += [(r.attributes["name"], r.attributes["value"]) for r in button.form.radios if r.is_checked]
        if "name" in button.attributes:
            fields.append((button.attributes["name"], button.attributes["value"]))
        data: dict[str, list[str]] = {}
        for name, field_value in fields:
            data.setdefault(name, []).append(field_value)
        return data


def start_quiz(client: TestClient) -> QuizPage:
    return QuizPage(client, client.post("/quiz/start"))
