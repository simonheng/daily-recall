"""Asking the card maker for the people, events and empires in notes."""

import json
import logging

import pytest

from quiz.llm.base import LLMError
from quiz.llm.fake import FakeProvider
from quiz.llm.timeline import (
    MAX_THINGS,
    PIECE_CHARS,
    TIMELINE_SCHEMA,
    TIMELINE_SYSTEM_PROMPT,
    read_timeline,
)
from quiz.timeline import checked_entry
from tests.raw_cards import ruler, things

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
    assert '"the 1840s" is "about", with "1840" as "start" and "" as "end"' in TIMELINE_SYSTEM_PROMPT


def test_the_example_passes_our_own_checks():
    example_notes = TIMELINE_SYSTEM_PROMPT.split("Example notes:\n")[1].split("\n\n")[0]
    example = json.loads(TIMELINE_SYSTEM_PROMPT.split("Example answer:\n")[1])
    fields = set(TIMELINE_SCHEMA["properties"]["things"]["items"]["required"])

    entries = [checked_entry(thing, example_notes) for thing in example["things"]]

    assert all(set(thing) == fields for thing in example["things"])
    assert {entry.kind for entry in entries} == {"period", "ruled", "event"}
    assert any(entry.start_year is None for entry in entries)
