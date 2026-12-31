"""Timeline: three to five people, events or empires, each to tap to its time.

No model writes these cards: the app makes them from the timeline of a topic (quiz/generation/timeline.py).
The times are the places, in order, and the names are shuffled.
"""

from pydantic import BaseModel, Field, model_validator

from quiz.question_types.base import CleanText, require_all_different
from quiz.question_types.kinds import Kind
from quiz.question_types.placement import PlacementQuestion


class TimedThing(BaseModel):
    name: CleanText
    # The words of the notes for when it was, which the question shows as they are.
    when: CleanText
    quote: CleanText


class TimelineOrder(PlacementQuestion):
    kind = Kind.TIMELINE_ORDER
    label = "Place in time"
    from_timeline = True
    # As with match pairs: tapping a time makes it the one to choose a name for.
    emptied_place_is_next = True

    # In order of time. No name and no time is used twice, so there is one solution.
    things: list[TimedThing] = Field(min_length=3, max_length=5)

    @model_validator(mode="after")
    def check_each_side_differs(self) -> "TimelineOrder":
        require_all_different([thing.name for thing in self.things], "The names must all be different.")
        require_all_different([thing.when for thing in self.things], "The times must all be different.")
        return self

    def quotes(self) -> list[str]:
        return [thing.quote for thing in self.things]

    def with_quotes(self, quotes: list[str]) -> "TimelineOrder":
        things = [
            TimedThing(name=thing.name, when=thing.when, quote=quote)
            for thing, quote in zip(self.things, quotes, strict=True)
        ]
        return TimelineOrder(things=things)

    def editable_texts(self) -> dict[str, str]:
        texts = {}
        for number, thing in enumerate(self.things, start=1):
            texts[f"Name {number}"] = thing.name
            texts[f"When {number}"] = thing.when
        return texts

    def with_texts(self, texts: dict[str, str]) -> "TimelineOrder":
        things = [
            TimedThing(name=texts[f"Name {number}"], when=texts[f"When {number}"], quote=thing.quote)
            for number, thing in enumerate(self.things, start=1)
        ]
        return TimelineOrder(things=things)

    # A place is a time, and a choice is a name.

    def place_texts(self) -> list[str]:
        return [thing.when for thing in self.things]

    def choice_texts(self) -> list[str]:
        return [thing.name for thing in self.things]

    def right_placements(self) -> list[int]:
        return list(range(len(self.things)))
