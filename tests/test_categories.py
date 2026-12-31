"""The categories of a topic: which names the app knows, and what it calls them."""

from quiz.categories import category_labels, known_categories


def test_unknown_names_are_dropped():
    assert known_categories(["astrology", "history", ""]) == ["history"]


def test_the_known_ones_come_once_each_and_in_the_order_of_the_app():
    assert known_categories(["philosophy", "history", "philosophy"]) == ["history", "philosophy"]


def test_the_labels_are_those_of_the_known_names():
    assert category_labels(["philosophy", "astrology"]) == ["Philosophy"]
    assert category_labels([]) == []
