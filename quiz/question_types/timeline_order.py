"""Timeline: three to five people, events or empires, each to tap to its time.

No model writes these cards: the app makes them from the timeline of a topic (quiz/generation/timeline.py).
The times are the places, in order, and the names are shuffled. In "What came first?", about two topics, the
places are 1 to 4, and the times come after the answer.
"""

from pydantic import BaseModel, Field, model_validator

from quiz.question_types.base import CleanText, WebPage, require_all_different
from quiz.question_types.kinds import Kind
from quiz.question_types.placement import PlacementQuestion


class TimedThing(BaseModel):
    name: CleanText
    # The words of the notes for when it was, which the question shows as they are.
    when: CleanText
    quote: CleanText
    # Only for a time that is not from the notes: the page on the internet that says it, with its title.
    web_url: str = ""
    web_title: str = ""
    # Only in a question about two topics: the title of the one it is from.
    topic_title: str = ""

    def edited(self, name: str, when: str) -> "TimedThing":
        """A copy with other texts, checked."""
        # Made anew, and not copied, so that the new texts are checked.
        new_thing = TimedThing(**self.model_dump() | {"name": name, "when": when})
        if new_thing.when != self.when:
            # The page on the internet does not say a time that was typed by hand.
            new_thing = new_thing.model_copy(update={"web_url": "", "web_title": ""})
        return new_thing


class TimelineOrder(PlacementQuestion):
    kind = Kind.TIMELINE_ORDER
    label = "Place in time"
    from_timeline = True
    # As with match pairs: tapping a time makes it the one to choose a name for.
    emptied_place_is_next = True

    # In order of time. No name and no time is used twice, so there is one solution.
    things: list[TimedThing] = Field(min_length=3, max_length=5)
    # False for "What came first?": the times would give the order away.
    shows_years: bool = True

    @model_validator(mode="after")
    def check_each_side_differs(self) -> "TimelineOrder":
        require_all_different([thing.name for thing in self.things], "The names must all be different.")
        require_all_different([thing.when for thing in self.things], "The times must all be different.")
        return self

    def quotes(self) -> list[str]:
        return [thing.quote for thing in self.things]

    def with_quotes(self, quotes: list[str]) -> "TimelineOrder":
        things = [
            thing.model_copy(update={"quote": quote})
            for thing, quote in zip(self.things, quotes, strict=True)
        ]
        return TimelineOrder(things=things, shows_years=self.shows_years)

    def editable_texts(self) -> dict[str, str]:
        texts = {}
        for number, thing in enumerate(self.things, start=1):
            texts[f"Name {number}"] = thing.name
            texts[f"When {number}"] = thing.when
        return texts

    def with_texts(self, texts: dict[str, str]) -> "TimelineOrder":
        things = [
            thing.edited(texts[f"Name {number}"], texts[f"When {number}"])
            for number, thing in enumerate(self.things, start=1)
        ]
        return TimelineOrder(things=things, shows_years=self.shows_years)

    def web_sources(self) -> dict[str, WebPage]:
        return {thing.when: WebPage(thing.web_url, thing.web_title) for thing in self.things if thing.web_url}

    def web_page_of_place(self, place: int) -> WebPage | None:
        return self.web_sources().get(self.things[place].when)

    # A place is a time, or a number in the order, and a choice is a name.

    def place_texts(self) -> list[str]:
        if self.shows_years:
            return [thing.when for thing in self.things]
        return [str(number) for number in range(1, len(self.things) + 1)]

    def choice_texts(self) -> list[str]:
        if self.shows_years:
            return [thing.name for thing in self.things]
        return [f"{thing.name} ({thing.topic_title})" for thing in self.things]

    def answer_line(self, place: str, choice: str) -> str:
        line = super().answer_line(place, choice)
        if self.shows_years:
            return line
        # Where the place is only a number, the answer says when it was.
        thing = self.things[self.choice_texts().index(choice)]
        return f"{line}, {thing.when}"

    def right_placements(self) -> list[int]:
        return list(range(len(self.things)))
