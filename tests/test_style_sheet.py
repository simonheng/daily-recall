"""The style sheet: a block of colours for every scheme, no colour anywhere else, and readable text."""

import re

import pytest

from quiz.preferences import COLOR_SCHEMES, DEFAULT_COLOR_SCHEME
from quiz.web.helpers import STATIC_DIR, TEMPLATES_DIR

TEXT_COLOURS = ["--ink", "--muted", "--accent", "--correct", "--partial", "--wrong"]
BACKGROUNDS = ["--paper", "--card", "--field", "--notice"]
ALL_COLOURS = {*TEXT_COLOURS, *BACKGROUNDS, "--line", "--accent-ink"}
# What WCAG asks for text of a normal size.
MINIMUM_CONTRAST = 4.5

SCHEME_BLOCK = re.compile(r'(?::root,\s*)?\[data-scheme="(\w+)"\]\s*\{([^}]*)\}')
STYLE_SHEET = re.sub(r"/\*.*?\*/", "", (STATIC_DIR / "style.css").read_text(), flags=re.DOTALL)
SCHEMES = {
    name: dict(re.findall(r"([\w-]+):\s*([^;]+);", block))
    for name, block in SCHEME_BLOCK.findall(STYLE_SHEET)
}

HEX_OR_FUNCTION_COLOUR = re.compile(r"(?<!&)#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(")
NAMED_COLOUR = re.compile(
    r"(?<![-\w])(white|black|red|green|blue|yellow|orange|purple|pink|brown|gr[ae]y|silver|beige|ivory)(?![-\w])"
)
# A shadow is darkness, not a colour of a scheme.
NEUTRAL_SHADOW = re.compile(r"box-shadow:[^;]*rgba\(0, 0, 0, 0\.\d+\);")


def test_every_scheme_has_a_block_of_colours_and_every_block_is_a_scheme():
    assert set(SCHEMES) == set(COLOR_SCHEMES)


@pytest.mark.parametrize("scheme", COLOR_SCHEMES)
def test_a_scheme_sets_all_colours_and_how_the_browser_draws_its_own_parts(scheme):
    assert set(SCHEMES[scheme]) == ALL_COLOURS | {"color-scheme"}
    assert SCHEMES[scheme]["color-scheme"] == ("dark" if scheme == "night" else "light")


def test_a_page_without_a_scheme_has_the_colours_of_the_default():
    first_block = SCHEME_BLOCK.search(STYLE_SHEET)

    assert first_block.group(0).startswith(":root,")
    assert first_block.group(1) == DEFAULT_COLOR_SCHEME


def test_the_style_sheet_has_no_colour_outside_the_schemes():
    other_rules = NEUTRAL_SHADOW.sub("", SCHEME_BLOCK.sub("", STYLE_SHEET))
    values = " ".join(re.findall(r":([^;{}]*);", other_rules))

    assert HEX_OR_FUNCTION_COLOUR.findall(other_rules) == []
    assert NAMED_COLOUR.findall(values) == []


@pytest.mark.parametrize("template", sorted(TEMPLATES_DIR.rglob("*.html")), ids=lambda path: path.name)
def test_a_template_writes_no_colour(template):
    html = template.read_text()

    assert HEX_OR_FUNCTION_COLOUR.findall(html) == []
    assert "style=" not in html


@pytest.mark.parametrize("scheme", COLOR_SCHEMES)
def test_text_can_be_read(scheme):
    pairs = [(text, background) for text in TEXT_COLOURS for background in BACKGROUNDS]
    pairs.append(("--accent-ink", "--accent"))
    colours = SCHEMES[scheme]

    too_faint = {
        (text, background): ratio
        for text, background in pairs
        if (ratio := contrast(colours[text], colours[background])) < MINIMUM_CONTRAST
    }

    assert too_faint == {}


def contrast(one_colour: str, other_colour: str) -> float:
    """The contrast ratio of WCAG, from 1 (the same) to 21 (black on white)."""
    darker, lighter = sorted([luminance(one_colour), luminance(other_colour)])
    return (lighter + 0.05) / (darker + 0.05)


def luminance(colour: str) -> float:
    """How light a colour such as "#1c1c1e" looks, from 0 to 1."""
    red, green, blue = (linear(int(colour[start : start + 2], 16) / 255) for start in (1, 3, 5))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def linear(channel: float) -> float:
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def test_a_button_that_is_disabled_does_not_have_the_hand_cursor():
    rules = re.findall(r"([^{}]*)\{([^}]*)\}", STYLE_SHEET)
    disabled_cursors = [
        cursor
        for selector, body in rules
        if ".button:disabled" in selector
        for cursor in re.findall(r"cursor:\s*([\w-]+)", body)
    ]

    assert disabled_cursors == ["default"]
