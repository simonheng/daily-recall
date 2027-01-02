"""Asking the card maker for the people, events and empires in notes."""

import json
import logging

import pytest

from quiz.llm.base import MAX_SEARCHES, LLMError, SearchedAnswer
from quiz.llm.fake import FakeProvider
from quiz.llm.timeline import (
    MAX_THINGS,
    MOST_THINGS_IN_A_SEARCH,
    PIECE_CHARS,
    TIMELINE_SCHEMA,
    TIMELINE_SYSTEM_PROMPT,
    YEARS_SCHEMA,
    YEARS_SYSTEM_PROMPT,
    look_up_years,
    read_timeline,
)
from quiz.models import TimelineEntry
from quiz.timeline.checks import checked_entry, looked_up_years
from tests.raw_cards import SEARCHED_PAGE, ruler, things

NOTES = "Henry VII ruled from 1485 to 1509."
# Two paragraphs that don't fit one piece together.
FIRST_PIECE = "Henry VII ruled from 1485 to 1509. " + "The court was busy. " * 300
SECOND_PIECE = "Henry VIII ruled from 1509 to 1547. " + "The court was quiet. " * 300
TWO_PIECES = f"{FIRST_PIECE}\n\n{SECOND_PIECE}"


def test_one_request_with_the_title_the_groups_and_the_notes():
    provider = FakeProvider([things(ruler("Henry VII", "1485", "1509"))])

    [entry] = read_timeline(provider, "England", NOTES, ["Kings of England", "Kings of England", ""])

    assert (entry.name, entry.start_year, entry.end_year) == ("Henry VII", 1485, 1509)
    [call] = provider.calls
    assert call.system == TIMELINE_SYSTEM_PROMPT
    assert call.schema == TIMELINE_SCHEMA
    assert "Title: England" in call.user
    assert "<groups>\nKings of England\n</groups>" in call.user
    assert f"<notes>\n{NOTES}\n</notes>" in call.user
    assert not call.searched


def test_what_fails_a_check_is_dropped_and_logged(caplog):
    caplog.set_level(logging.INFO, logger="quiz.llm.timeline")
    provider = FakeProvider([things(ruler("Henry VII", "1486", "1509"), ruler("Henry VII", "1485", "1509"))])

    entries = read_timeline(provider, "England", NOTES, [])

    assert [entry.start_year for entry in entries] == [1485]
    assert "1486" in caplog.text


def test_nothing_is_a_normal_answer():
    assert read_timeline(FakeProvider([things()]), "England", NOTES, []) == []


def test_an_answer_without_a_list_is_an_error():
    with pytest.raises(LLMError):
        read_timeline(FakeProvider([{"cards": []}]), "England", NOTES, [])


def test_long_notes_are_read_in_pieces_and_later_ones_get_the_groups_found_so_far():
    provider = FakeProvider(
        [
            things(ruler("Henry VII", "1485", "1509", group="Tudors")),
            things(ruler("Henry VIII", "1509", "1547", group="Tudors")),
        ]
    )

    entries = read_timeline(provider, "England", TWO_PIECES, ["Kings of Wessex"])

    assert [entry.name for entry in entries] == ["Henry VII", "Henry VIII"]
    first, second = [call.user for call in provider.calls]
    assert "<groups>\nKings of Wessex\n</groups>" in first
    assert "<groups>\nKings of Wessex\nTudors\n</groups>" in second
    assert "Henry VIII ruled" not in first
    assert "Henry VII ruled" not in second
    assert max(len(first), len(second)) < PIECE_CHARS + 1_000


def test_a_failing_piece_fails_all():
    provider = FakeProvider([things(ruler("Henry VII", "1485", "1509")), LLMError("No answer.")])

    with pytest.raises(LLMError):
        read_timeline(provider, "England", TWO_PIECES, [])


def test_the_prompt_asks_for_a_limited_number_and_never_for_the_models_own_years():
    assert f"At most {MAX_THINGS}" in TIMELINE_SYSTEM_PROMPT
    assert "Never a year from your own knowledge" in TIMELINE_SYSTEM_PROMPT
    assert TIMELINE_SCHEMA["properties"]["things"]["maxItems"] == MAX_THINGS


def test_the_prompt_says_how_to_write_a_decade():
    assert (
        '"the 1840s" or "the 1800s" is not a century: it is "about", with "1840" or "1800" as "start" and '
        '"" as "end"'
    ) in TIMELINE_SYSTEM_PROMPT


def test_the_example_passes_our_own_checks():
    example_notes = TIMELINE_SYSTEM_PROMPT.split("Example notes:\n")[1].split("\n\n")[0]
    example = json.loads(TIMELINE_SYSTEM_PROMPT.split("Example answer:\n")[1])
    fields = set(TIMELINE_SCHEMA["properties"]["things"]["items"]["required"])

    entries = [checked_entry(thing, example_notes) for thing in example["things"]]

    assert all(set(thing) == fields for thing in example["things"])
    assert {entry.kind for entry in entries} == {"period", "ruled", "event"}
    assert any(entry.start_year is None for entry in entries)


def test_the_prompt_leaves_out_what_the_notes_are_about_as_a_whole_without_a_year():
    assert "Do not list what the notes as a whole are about when they give it no year" in (
        TIMELINE_SYSTEM_PROMPT
    )


# --- Years that the notes don't have ---------------------------------------------------------------

PAGES = {
    SEARCHED_PAGE: " List of kings ",
    "ftp://example.com/kings": "A file",
    "javascript:alert(1)": "A script",
}


def undated(name: str, kind: str = "ruled", group: str = "Kings of Israel") -> TimelineEntry:
    return TimelineEntry(name=name, kind=kind, group_name=group, quote=f"{name} was a secret of the notes.")


def answer(
    name: str, start: str = "885", end: str = "880", kind: str = "ruled", url: str = SEARCHED_PAGE
) -> dict:
    """One thing as the model writes it after its search."""
    return {
        "name": name,
        "kind": kind,
        "start": start,
        "end": end,
        "precision": "year",
        "era": "BC",
        "page_url": url,
        "page_quote": f"{name} reigned from {start} to {end} BC.",
    }


def searched(*answers: dict) -> FakeProvider:
    return FakeProvider([SearchedAnswer({"things": list(answers)}, PAGES)])


def years_found_for_zimri(provider: FakeProvider) -> list[int | None]:
    """The first year of each row that a search for Zimri alone brings."""
    return [row.start_year for row in look_up_years(provider, "Kings", [undated("Zimri")])]


def test_one_search_request_with_the_title_names_kinds_and_groups_and_never_the_notes():
    provider = searched(answer("Zimri"))
    things = [undated("Zimri"), undated("The Old Kingdom", kind="period", group="")]

    found = look_up_years(provider, "Kings", things)

    [call] = provider.calls
    assert call.searched
    assert (call.system, call.schema) == (YEARS_SYSTEM_PROMPT, YEARS_SCHEMA)
    assert "Title: Kings\n" in call.user
    listed = call.user.split("<things>\n")[1].split("\n</things>")[0].splitlines()
    assert [json.loads(line) for line in listed] == [
        {"name": "Zimri", "kind": "ruled", "group": "Kings of Israel"},
        {"name": "The Old Kingdom", "kind": "period", "group": ""},
    ]
    assert "secret of the notes" not in call.system + call.user
    # A row for each thing that was asked, in that order, not saved.
    zimri, kingdom = found
    assert (zimri.name, zimri.kind, zimri.looked_up) == ("Zimri", "ruled", True)
    assert (zimri.when_text, zimri.start_year, zimri.end_year) == ("885 - 880 BC", -885, -880)
    assert (zimri.precision, zimri.web_url, zimri.web_title) == ("year", SEARCHED_PAGE, "List of kings")
    assert (kingdom.name, kingdom.kind, kingdom.looked_up) == ("The Old Kingdom", "period", True)
    assert (kingdom.start_year, kingdom.web_url) == (None, None)


@pytest.mark.parametrize(
    "raw, problem",
    [
        (answer("Omri"), "a name that was not asked"),
        (answer("Zimri", kind="lived"), "a name that was not asked"),
        ({"name": ["Zimri"], "kind": {}}, "a name that was not asked"),
        ("Zimri", "not an object"),
        (answer("Zimri", url="https://example.com/made-up"), "not one that the search found"),
        (answer("Zimri", url=""), "not one that the search found"),
        (answer("Zimri", url="javascript:alert(1)"), "does not start with http"),
        (answer("Zimri", url="ftp://example.com/kings"), "does not start with http"),
        (answer("Zimri", start="880", end="885"), "it ends before it starts"),
        (answer("Zimri", start="about 885") | {"page_quote": "about 885"}, "not a year"),
        (answer("Zimri") | {"page_quote": ""}, "no words of the page"),
        (answer("Zimri") | {"page_quote": ["885", "880"]}, "no words of the page"),
        (answer("Zimri") | {"page_quote": "Zimri was king for seven days."}, "not in the words of the page"),
        (
            answer("Zimri") | {"page_quote": "Zimri took the throne in 885 BC."},
            "not in the words of the page",
        ),
        (answer("Zimri", start="9", end="") | {"precision": "century"}, "unknown precision"),
    ],
)
def test_what_comes_back_is_checked(raw, problem, caplog):
    caplog.set_level(logging.INFO)

    assert years_found_for_zimri(searched(raw)) == [None]

    assert problem in caplog.text


def test_the_years_are_written_with_the_words_of_the_topic():
    zimri_answer = answer("Zimri", start="27", end="14") | {"era": "BC to AD"}
    things = [undated("Zimri"), undated("Omri")]

    zimri, omri = look_up_years(searched(zimri_answer), "Kings", things, common_era=True)

    assert zimri.when_text == "27 BCE - 14 CE"
    assert omri.when_text is None


@pytest.mark.parametrize(
    "start, end, page_quote",
    [
        ("885", "880", "Zimri (885-80 BC)"),
        ("10000", "9000", "from 10,000 to 9,000 BC"),
        ("885", "", "Zimri became king in 885 BC"),
    ],
)
def test_the_words_of_the_page_can_write_a_year_in_any_way(start, end, page_quote):
    provider = searched(answer("Zimri", start=start, end=end) | {"page_quote": page_quote})

    assert years_found_for_zimri(provider) == [-int(start)]


def test_an_answer_without_the_words_of_its_page_still_counts_as_looked_up():
    provider = searched(answer("Zimri") | {"page_quote": ""})

    [zimri] = look_up_years(provider, "Kings", [undated("Zimri")])

    assert (zimri.looked_up, zimri.start_year, zimri.web_url) == (True, None, None)


def test_the_search_asks_for_the_words_of_a_page_that_can_be_trusted():
    prompt = " ".join(YEARS_SYSTEM_PROMPT.split())

    assert '"page_quote": the words of that page that name the thing and say these years' in prompt
    assert "leave the thing out, also when you know the years yourself" in prompt
    assert "never a shop, a blog or a forum" in prompt
    assert "page_quote" in YEARS_SCHEMA["properties"]["things"]["items"]["required"]


def test_the_search_is_asked_for_no_centuries():
    precision = YEARS_SCHEMA["properties"]["things"]["items"]["properties"]["precision"]

    assert precision["enum"] == ["year", "about"]
    assert "only gives a century" in YEARS_SYSTEM_PROMPT


def test_a_name_counts_apart_from_case_and_punctuation_and_the_first_answer_counts():
    provider = searched(answer("zimri."), answer("Zimri", start="700", end="690"))

    assert years_found_for_zimri(provider) == [-885]


def test_nothing_found_is_a_normal_answer():
    assert years_found_for_zimri(searched()) == [None]


@pytest.mark.parametrize(
    "response", [SearchedAnswer({"years": []}, PAGES), LLMError("The search found no pages.")]
)
def test_a_search_that_gives_no_list_is_an_error(response):
    with pytest.raises(LLMError):
        look_up_years(FakeProvider([response]), "Kings", [undated("Zimri")])


def test_the_search_prompt_leaves_out_what_is_not_certain():
    assert f"at most {MAX_SEARCHES} times" in YEARS_SYSTEM_PROMPT
    assert "could be two different" in YEARS_SYSTEM_PROMPT
    assert "not certain" in YEARS_SYSTEM_PROMPT
    # An answer without a search has no pages, so it is told as a failure, and each tap costs again.
    assert "Always search at least once before you answer" in YEARS_SYSTEM_PROMPT
    assert YEARS_SCHEMA["properties"]["things"]["maxItems"] == MOST_THINGS_IN_A_SEARCH == 12


def test_the_example_of_the_search_passes_our_own_checks():
    example = json.loads(YEARS_SYSTEM_PROMPT.split("Example answer:\n")[1])
    fields = set(YEARS_SCHEMA["properties"]["things"]["items"]["required"])

    assert all(set(thing) == fields for thing in example["things"])
    assert all(looked_up_years(thing, thing["kind"]).when_text for thing in example["things"])
