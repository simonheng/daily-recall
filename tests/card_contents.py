"""Small, valid contents of the kinds that have one, for the tests."""

from quiz.question_types.match_pairs import MatchPairs
from quiz.question_types.order_events import OrderEvents
from quiz.question_types.sort_groups import SortGroups
from quiz.question_types.spot_mistake import SpotMistake
from quiz.question_types.timeline_order import TimelineOrder
from quiz.question_types.who_am_i import Clue, WhoAmI


def order_events(*texts: str) -> OrderEvents:
    texts = texts or ("Ashur is founded", "Nineveh becomes the capital", "Nineveh falls")
    return OrderEvents(events=[{"text": text, "quote": f"quote about {text}"} for text in texts])


def match_pairs(*sides: tuple[str, str]) -> MatchPairs:
    sides = sides or (("Sennacherib", "Nineveh"), ("Sargon II", "Khorasan"), ("Ashurnasirpal II", "Nimrud"))
    return MatchPairs(pairs=[{"left": left, "right": right, "quote": f"{left}: q"} for left, right in sides])


def timeline_order(*things: tuple[str, str]) -> TimelineOrder:
    """Things as (name, when), in order of time."""
    things = things or (("Henry VII", "1485"), ("Henry VIII", "1509"), ("Edward VI", "1547"))
    return TimelineOrder(
        things=[{"name": name, "when": when, "quote": f"{name}: q"} for name, when in things]
    )


def sort_groups(groups: list[str] | None = None, statement_groups: list[str] | None = None) -> SortGroups:
    statement_groups = statement_groups or ["Assyria", "Babylonia", "Assyria", "Babylonia"]
    statements = [
        {"text": f"Statement about {number}", "group": group, "quote": f"quote {number}"}
        for number, group in enumerate(statement_groups, start=1)
    ]
    return SortGroups(groups=groups or ["Assyria", "Babylonia"], statements=statements)


def spot_mistake(**changes: str) -> SpotMistake:
    texts = {
        "passage": "Nineveh fell in 612 BC to the Medes and Babylonians.",
        "original_phrase": "612 BC",
        "wrong_phrase": "539 BC",
    }
    return SpotMistake(**(texts | changes))


def who_am_i(*texts: str) -> WhoAmI:
    texts = texts or ("I collected tablets.", "I ruled Assyria.", "My library was in Nineveh.")
    return WhoAmI(clues=[Clue(text=text, quote=f"quote for {text}") for text in texts])
