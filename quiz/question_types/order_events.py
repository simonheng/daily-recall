"""Order events: three to five events to tap from first to last."""

import re
from itertools import dropwhile

from pydantic import BaseModel, Field, model_validator

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.puzzle_checks import PuzzleCheckPrompt
from quiz.llm.schemas import TEXT, YES_OR_NO, list_of, object_with
from quiz.notes.texts import contains_words, simplified_text
from quiz.question_types.base import CleanText, require_all_different
from quiz.question_types.kinds import Kind
from quiz.question_types.placement import PlacementQuestion

# A date can start with these words without becoming another date.
WORDS_BEFORE_A_DATE = {"in", "on", "at", "the", "year"}

ORDER_EVENTS_PROMPT = CardPrompt(
    instructions="""\
Make one card with 3 to 5 events that the reader puts in the right order.

An event is something that happened at one moment, such as a battle, a death or a move. A fact, an opinion or
a situation that went on for years is not an event. For every event, the notes must say when it happened:
with a date, or with words such as "after that". Events at the same time do not go together. If the notes do
not have 3 such events, answer {"cards": []}.
- "question": says what to put in order.
- "events": the events in the right order, from first to last. Each event has:
  - "when": the words of the notes that say when it happened, copied exactly, such as "in 510 BC" or "two
    years later".
  - "text": the event in a few words. Leave out dates and words like "first" or "later": they give the order
    away.
  - "quote": the sentence of the notes that tells about this event.
""",
    example_notes=(
        "Athens drove out its last tyrant in 510 BC. Two years later Cleisthenes reformed the "
        "constitution. In 490 BC the Athenians beat the Persians at Marathon."
    ),
    example_cards=[
        {
            "question": "Put these events in the history of Athens in order.",
            "content": {
                "events": [
                    {
                        "when": "in 510 BC",
                        "text": "The last tyrant is driven out",
                        "quote": "Athens drove out its last tyrant in 510 BC.",
                    },
                    {
                        "when": "Two years later",
                        "text": "Cleisthenes reforms the constitution",
                        "quote": "Two years later Cleisthenes reformed the constitution.",
                    },
                    {
                        "when": "In 490 BC",
                        "text": "The Persians lose at Marathon",
                        "quote": "In 490 BC the Athenians beat the Persians at Marathon.",
                    },
                ]
            },
        }
    ],
    card_schema=object_with(
        question=TEXT,
        # "when" comes first: it makes the model find the time of an event before it takes it as one.
        content=object_with(events=list_of(object_with(when=TEXT, text=TEXT, quote=TEXT), max_items=5)),
    ),
)

ORDER_EVENTS_CHECK = PuzzleCheckPrompt(
    instructions="""\
The reader sees the events in another order and puts them in order of time.
- "when": for each event, what the notes say about when it happened, in a few words, or "unknown".
- "reason": one short sentence.
- "good": true only if every event is something that happened, not a fact, an opinion or a situation, and the
  notes make clear for every two in a row that the first one came first. Events at the same time are not good.
  Years BC go down as time goes on. Years that go down are right only when the notes are about a time BC.""",
    schema=object_with(when=list_of(TEXT, max_items=5), reason=TEXT, good=YES_OR_NO),
)


class Event(BaseModel):
    text: CleanText
    quote: CleanText
    # The words of the notes for when it happened, as the LLM gives them to a new card. Only for the checks
    # of a new card: never stored or shown, and None for a stored card and one written by hand.
    when: str | None = Field(default=None, exclude=True)


class OrderEvents(PlacementQuestion):
    kind = Kind.ORDER_EVENTS
    label = "Order events"
    special_prompt = ORDER_EVENTS_PROMPT
    puzzle_check = ORDER_EVENTS_CHECK

    # In the right order.
    events: list[Event] = Field(min_length=3, max_length=5)

    @model_validator(mode="after")
    def check_events_differ(self) -> "OrderEvents":
        require_all_different([event.text for event in self.events], "The events must all be different.")
        return self

    def quotes(self) -> list[str]:
        return [event.quote for event in self.events]

    def with_quotes(self, quotes: list[str]) -> "OrderEvents":
        events = [
            Event(text=event.text, quote=quote) for event, quote in zip(self.events, quotes, strict=True)
        ]
        return OrderEvents(events=events)

    def problem_in_new_card(self, answer: str, section: str, other_section: str) -> str:
        whens = [event.when for event in self.events if event.when is not None]
        if not all(_notes_say_when(section, when) for when in whens):
            return "the notes don't say when an event happened"
        # Words without a number, such as "after that", can point to different moments each time.
        dates = [_without_leading_words(when) for when in whens if _numbers_in(when)]
        if len(set(dates)) < len(dates):
            return "two events happened at the same date"
        return ""

    def puzzle_text(self, answer: str) -> str:
        events = "\n".join(f"{number}. {event.text}" for number, event in enumerate(self.events, start=1))
        return f"Events in the intended order:\n{events}"

    def editable_texts(self) -> dict[str, str]:
        return {f"Event {number}": event.text for number, event in enumerate(self.events, start=1)}

    def with_texts(self, texts: dict[str, str]) -> "OrderEvents":
        events = [
            Event(text=texts[f"Event {number}"], quote=event.quote)
            for number, event in enumerate(self.events, start=1)
        ]
        return OrderEvents(events=events)

    # A place is a position in the order, and a choice is an event.

    def place_texts(self) -> list[str]:
        return [f"{number}." for number in range(1, len(self.events) + 1)]

    def choice_texts(self) -> list[str]:
        return [event.text for event in self.events]

    def right_placements(self) -> list[int]:
        return list(range(len(self.events)))

    def answer_line(self, place: str, choice: str) -> str:
        return f"{place} {choice}"


def _notes_say_when(notes: str, when: str) -> bool:
    # A model writes a date its own way, such as "in 356 BC" for "born in 356 and died in 323 BC", or "490 BC"
    # for "490BC". So of a date only the numbers are looked up.
    numbers = _numbers_in(when)
    if not numbers:
        return contains_words(notes, when)
    return set(numbers) <= set(_numbers_in(notes))


def _numbers_in(text: str) -> list[str]:
    """Every run of digits, also one that sticks to letters: "4th of May, 490BC" has "4" and "490"."""
    return re.findall(r"\d+", text)


def _without_leading_words(date: str) -> str:
    words = simplified_text(date).split()
    return " ".join(dropwhile(lambda word: word in WORDS_BEFORE_A_DATE, words))
