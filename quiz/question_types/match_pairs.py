"""Match pairs: three to five items, each with the one thing that belongs to it."""

from pydantic import BaseModel, Field, model_validator

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.schemas import TEXT, list_of, object_with
from quiz.notes.texts import contains_words
from quiz.question_types.base import CleanText, require_all_different
from quiz.question_types.kinds import Kind
from quiz.question_types.placement import PlacementQuestion

MATCH_PAIRS_PROMPT = CardPrompt(
    instructions="""\
Make one card with 3 to 5 pairs that the reader matches, such as people and their ideas, or terms and their
meaning.
- "question": says what to match.
- "pairs": each pair has:
  - "left": the item, in a few words.
  - "right": what belongs to it, in a few words. It fits only this item and does not repeat the item's name.
  - "quote": the sentence of the notes that links the two.

All pairs are of the same sort. If the notes have fewer than 3 such pairs, answer {"cards": []}.
""",
    example_notes=(
        "Thales taught that everything comes from water. For Heraclitus everything is always changing. "
        "Parmenides argued that change is an illusion."
    ),
    example_cards=[
        {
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
    card_schema=object_with(
        question=TEXT,
        content=object_with(pairs=list_of(object_with(left=TEXT, right=TEXT, quote=TEXT), max_items=5)),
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
        if any(contains_words(pair.right, pair.left) for pair in self.pairs):
            return "a match contains the item it belongs to"
        return ""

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
