"""Match pairs: three to five items, each with the one thing that belongs to it."""

from pydantic import BaseModel, Field, model_validator

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.puzzle_checks import PuzzleCheckPrompt
from quiz.llm.schemas import TEXT, YES_OR_NO, list_of, object_with
from quiz.notes.texts import contains_words
from quiz.question_types.base import CleanText, require_all_different
from quiz.question_types.kinds import Kind
from quiz.question_types.placement import PlacementQuestion

MATCH_PAIRS_PROMPT = CardPrompt(
    instructions="""\
Make one card with 3 to 5 pairs that the reader matches.

First look for one sort of thing of which the notes name 3 or more, such as kings, cities, inventions or
terms, and for one sort of fact that the notes give about each of them, such as what the king built. Most
notes do not have this. Then answer {"cards": []}. Never fill a card with loose facts about different
things: a king, a city and a law do not go together.
- "items_are": what every item is, such as "king". It must be true of each item.
- "matches_are": what every match says about its item, such as "what he built". It must be true of each
  match.
- "question": asks to match these two, such as "Match each king with what he built."
- "pairs": each pair has:
  - "left": the item, only its name.
  - "right": the fact, in a few words. It is not true of any other item, and names none of the items.
  - "quote": the sentence of the notes that links the two.
""",
    example_notes=(
        "Thales taught that everything comes from water. For Heraclitus everything is always changing. "
        "Parmenides argued that change is an illusion."
    ),
    example_cards=[
        {
            "items_are": "philosopher",
            "matches_are": "his main idea",
            "question": "Match each philosopher with his idea.",
            "content": {
                "pairs": [
                    {
                        "left": "Thales",
                        "right": "Everything comes from water",
                        "quote": "Thales taught that everything comes from water.",
                    },
                    {
                        "left": "Heraclitus",
                        "right": "Everything is always changing",
                        "quote": "For Heraclitus everything is always changing.",
                    },
                    {
                        "left": "Parmenides",
                        "right": "Change is an illusion",
                        "quote": "Parmenides argued that change is an illusion.",
                    },
                ]
            },
        }
    ],
    # "items_are" and "matches_are" are never stored: writing them first makes the model think about what
    # goes together before it writes the pairs.
    card_schema=object_with(
        items_are=TEXT,
        matches_are=TEXT,
        question=TEXT,
        content=object_with(pairs=list_of(object_with(left=TEXT, right=TEXT, quote=TEXT), max_items=5)),
    ),
)

MATCH_PAIRS_CHECK = PuzzleCheckPrompt(
    instructions="""\
The reader sees the items and, in another order, the matches, and finds out which match belongs to which
item.
- "items_are": for each item, what it is, in one or two words, such as "king", "god", "city", "period" or
  "law".
- "matches_tell": for each match, what it tells about its item, in one or two words, such as "year", "deed",
  "meaning" or "place".
- "reason": one short sentence.
- "good": true only if all items are of the same sort, all matches tell the same sort of thing, and the notes
  make each match true of one item only.""",
    schema=object_with(
        items_are=list_of(TEXT, max_items=5),
        matches_tell=list_of(TEXT, max_items=5),
        reason=TEXT,
        good=YES_OR_NO,
    ),
)


class Pair(BaseModel):
    left: CleanText
    right: CleanText
    quote: CleanText


class MatchPairs(PlacementQuestion):
    kind = Kind.MATCH_PAIRS
    label = "Match pairs"
    special_prompt = MATCH_PAIRS_PROMPT
    puzzle_check = MATCH_PAIRS_CHECK
    # Tapping an item makes it the one to choose a match for, also when that takes its match out.
    emptied_place_is_next = True

    # Items (left) with their matches (right). No text is used twice on a side, so there is one solution.
    pairs: list[Pair] = Field(min_length=3, max_length=5)

    @model_validator(mode="after")
    def check_each_side_differs(self) -> "MatchPairs":
        require_all_different([pair.left for pair in self.pairs], "The items must all be different.")
        require_all_different([pair.right for pair in self.pairs], "The matches must all be different.")
        return self

    def quotes(self) -> list[str]:
        return [pair.quote for pair in self.pairs]

    def with_quotes(self, quotes: list[str]) -> "MatchPairs":
        pairs = [
            Pair(left=pair.left, right=pair.right, quote=quote)
            for pair, quote in zip(self.pairs, quotes, strict=True)
        ]
        return MatchPairs(pairs=pairs)

    def problem_in_new_card(self, answer: str, section: str, other_section: str) -> str:
        # Its own item gives the answer away, and another one does too: that one is not its item.
        if any(contains_words(pair.right, item.left) for pair in self.pairs for item in self.pairs):
            return "a match contains the name of an item"
        return ""

    def puzzle_text(self, answer: str) -> str:
        pairs = "\n".join(f"- {pair.left} -> {pair.right}" for pair in self.pairs)
        return f"Items and their intended matches:\n{pairs}"

    def editable_texts(self) -> dict[str, str]:
        texts = {}
        for number, pair in enumerate(self.pairs, start=1):
            texts[f"Item {number}"] = pair.left
            texts[f"Match {number}"] = pair.right
        return texts

    def with_texts(self, texts: dict[str, str]) -> "MatchPairs":
        pairs = [
            Pair(left=texts[f"Item {number}"], right=texts[f"Match {number}"], quote=pair.quote)
            for number, pair in enumerate(self.pairs, start=1)
        ]
        return MatchPairs(pairs=pairs)

    # A place is an item, and a choice is a match.

    def place_texts(self) -> list[str]:
        return [pair.left for pair in self.pairs]

    def choice_texts(self) -> list[str]:
        return [pair.right for pair in self.pairs]

    def right_placements(self) -> list[int]:
        return list(range(len(self.pairs)))
