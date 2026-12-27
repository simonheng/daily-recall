"""Order events: three to five events to tap from first to last."""

from pydantic import BaseModel, Field, model_validator

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.schemas import TEXT, list_of, object_with
from quiz.question_types.base import CleanText, require_all_different
from quiz.question_types.kinds import Kind
from quiz.question_types.placement import PlacementQuestion

ORDER_EVENTS_PROMPT = CardPrompt(
    instructions="""\
Make one card with 3 to 5 events that the reader puts in the right order.
- "question": says what to put in order.
- "events": the events in the right order, from first to last. Each event has:
  - "text": the event in a few words. Leave out dates and words like "first" or "later": they give the order
    away.
  - "quote": the sentence of the notes that tells about this event.

The notes must make the order clear, for example with dates or with words like "after". If they do not, or
if they have fewer than 3 events, answer {"cards": []}.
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
                        "text": "The last tyrant is driven out",
                        "quote": "Athens drove out its last tyrant in 510 BC.",
                    },
                    {
                        "text": "Cleisthenes reforms the constitution",
                        "quote": "Two years later Cleisthenes reformed the constitution.",
                    },
                    {
                        "text": "The Persians lose at Marathon",
                        "quote": "In 490 BC the Athenians beat the Persians at Marathon.",
                    },
                ]
            },
        }
    ],
    card_schema=object_with(
        question=TEXT,
        content=object_with(events=list_of(object_with(text=TEXT, quote=TEXT), max_items=5)),
    ),
)


class Event(BaseModel):
    text: CleanText
    quote: CleanText


class OrderEvents(PlacementQuestion):
    kind = Kind.ORDER_EVENTS
    label = "Order events"
    special_prompt = ORDER_EVENTS_PROMPT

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
