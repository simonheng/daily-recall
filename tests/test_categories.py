"""The categories of a topic: which names the app knows, and what it calls them."""

import pytest

from quiz.categories import category_labels, has_timeline, known_categories
from quiz.models import Topic


def test_unknown_names_are_dropped():
    assert known_categories(["astrology", "history", ""]) == ["history"]


def test_the_known_ones_come_once_each_and_in_the_order_of_the_app():
    assert known_categories(["philosophy", "history", "philosophy"]) == ["history", "philosophy"]


def test_the_labels_are_those_of_the_known_names():
    assert category_labels(["philosophy", "astrology"]) == ["Philosophy"]
    assert category_labels([]) == []


@pytest.mark.parametrize(
    "categories, expected",
    [(["history"], True), (["philosophy"], True), (["astrology"], False), ([], False)],
)
def test_which_topics_have_a_timeline(categories, expected):
    assert has_timeline(Topic(categories=categories)) is expected
