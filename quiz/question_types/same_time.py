"""Around the same time: "Persia: who ruled around the time of Pericles?", with four choices from that
topic.

No model writes these cards: the app makes them from the timelines of two topics
(quiz/generation/timeline.py). The names are all it asks with. The times come after the answer. The choices
are in `Card.choices`, and the answer is tapped like multiple choice.
"""

from pydantic import Field, model_validator

from quiz.question_types.base import QuestionType, WebPage, require_all_different
from quiz.question_types.kinds import Kind
from quiz.question_types.timeline_order import TimedThing

# The labels of the things in the edit form, in the order of SameTime.things.
THING_LABELS = ["Asked about", "Right choice", "Wrong choice 1", "Wrong choice 2", "Wrong choice 3"]


class SameTime(QuestionType):
    kind = Kind.SAME_TIME
    label = "Around the same time"
    from_timeline = True

    # What the question is about, then the right choice and three wrong ones. Those four are from one topic,
    # and the first is from another.
    things: list[TimedThing] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def check_choices_differ(self) -> "SameTime":
        require_all_different(self.choices(), "The choices must all be different.")
        return self

    def quotes(self) -> list[str]:
        return [thing.quote for thing in self.things]

    def with_quotes(self, quotes: list[str]) -> "SameTime":
        things = [
            thing.model_copy(update={"quote": quote})
            for thing, quote in zip(self.things, quotes, strict=True)
        ]
        return SameTime(things=things)

    def solution(self) -> str:
        return self.things[1].name

    def choices(self) -> list[str]:
        # By name, which says nothing about which is right.
        return sorted(thing.name for thing in self.things[1:])

    def dated_lines(self) -> list[str]:
        return [f"{thing.name}, {thing.when}" for thing in self.things]

    def web_sources(self) -> dict[str, WebPage]:
        return {
            f"{thing.name}, {thing.when}": WebPage(thing.web_url, thing.web_title)
            for thing in self.things
            if thing.web_url
        }

    def editable_texts(self) -> dict[str, str]:
        texts = {}
        for label, thing in zip(THING_LABELS, self.things, strict=True):
            texts[label] = thing.name
            texts[f"When, {label.lower()}"] = thing.when
        return texts

    def with_texts(self, texts: dict[str, str]) -> "SameTime":
        things = [
            thing.edited(texts[label], texts[f"When, {label.lower()}"])
            for label, thing in zip(THING_LABELS, self.things, strict=True)
        ]
        return SameTime(things=things)
