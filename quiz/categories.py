"""What a topic is about. The user marks it, nothing is guessed, and a topic needs no category."""

# The names saved with a topic, and how the pages call them.
CATEGORIES = {"history": "History", "philosophy": "Philosophy"}


def known_categories(names: list[str]) -> list[str]:
    """Those of `names` that the app has, once each and in the order of CATEGORIES."""
    return [name for name in CATEGORIES if name in names]


def category_labels(names: list[str]) -> list[str]:
    return [CATEGORIES[name] for name in known_categories(names)]
