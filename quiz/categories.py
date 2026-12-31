"""What a topic is about. The user marks it, nothing is guessed, and a topic needs no category."""

from dataclasses import dataclass

from quiz.models import Topic


@dataclass(frozen=True)
class Category:
    label: str  # How the pages call it.
    has_timeline: bool  # Whether a topic of it gets a timeline of the people and events in its notes.


# By the names saved with a topic.
CATEGORIES = {
    "history": Category("History", has_timeline=True),
    "philosophy": Category("Philosophy", has_timeline=True),
}


def known_categories(names: list[str]) -> list[str]:
    """Those of `names` that the app has, once each and in the order of CATEGORIES."""
    return [name for name in CATEGORIES if name in names]


def category_labels(names: list[str]) -> list[str]:
    return [CATEGORIES[name].label for name in known_categories(names)]


def has_timeline(topic: Topic) -> bool:
    return any(CATEGORIES[name].has_timeline for name in known_categories(topic.categories))
