"""Tests for order, match and sort: the shuffle, checking an answer, and the rating with one retry."""

import subprocess
import sys
from pathlib import Path

import pytest

from quiz.models import Rating
from quiz.question_types.match_pairs import MatchPairs
from quiz.question_types.one_retry import puzzle_rating
from quiz.question_types.order_events import OrderEvents
from quiz.question_types.placement import NOT_PLACED, shuffled_order
from quiz.question_types.sort_groups import SortGroups

PROJECT_ROOT = Path(__file__).parent.parent

ORDER = OrderEvents(events=[{"text": text, "quote": "q"} for text in ["first", "second", "third"]])
MATCH = MatchPairs(pairs=[{"left": f"l{n}", "right": f"r{n}", "quote": "q"} for n in range(3)])
SORT = SortGroups(
    groups=["Assyria", "Babylonia"],
    statements=[
        {"text": f"Statement {number}", "group": group, "quote": "q"}
        for number, group in enumerate(["Assyria", "Babylonia", "Babylonia", "Assyria"])
    ],
)


# --- shuffled_order -------------------------------------------------------------------------------


@pytest.mark.parametrize("count", [2, 3, 4, 5, 6])
def test_shuffled_order_has_every_index_but_never_in_the_original_order(count):
    for seed_number in range(200):
        order = shuffled_order(count, f"card-{seed_number}")
        assert sorted(order) == list(range(count))
        assert order != list(range(count))


def test_same_seed_gives_the_same_order_and_seeds_differ():
    assert shuffled_order(5, "7-2") == shuffled_order(5, "7-2")
    assert len({tuple(shuffled_order(5, f"7-{review_count}")) for review_count in range(20)}) > 1


@pytest.mark.parametrize(("count", "order"), [(0, []), (1, [0])])
def test_nothing_to_shuffle(count, order):
    assert shuffled_order(count, "seed") == order


def test_shuffled_order_is_the_same_in_another_process():
    code = "from quiz.question_types.placement import shuffled_order; print(shuffled_order(6, 'card-7'))"
    # Every hash seed gives other hash() values, so this fails if the order depends on hash().
    outputs = [
        subprocess.run(
            [sys.executable, "-c", code],
            cwd=PROJECT_ROOT,
            env={"PYTHONHASHSEED": hash_seed},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        for hash_seed in ["1", "2"]
    ]

    assert outputs == [str(shuffled_order(6, "card-7"))] * 2


# --- check_placements -----------------------------------------------------------------------------


@pytest.mark.parametrize("content", [ORDER, MATCH])
def test_order_and_match_are_right_when_every_index_is_in_its_own_place(content):
    assert content.check_placements([0, 1, 2]) == [True, True, True]
    assert content.check_placements([0, 2, 1]) == [True, False, False]


def test_sort_compares_the_chosen_group_of_every_statement():
    assert SORT.check_placements([0, 1, 1, 0]) == [True, True, True, True]
    assert SORT.check_placements([0, 0, 0, 0]) == [True, False, False, True]


@pytest.mark.parametrize(
    ("content", "placements"),
    [
        (ORDER, []),
        (ORDER, [0, 1]),
        (ORDER, [0, 1, 2, 0]),
        (ORDER, [0, 1, 3]),
        (ORDER, [0, 1, NOT_PLACED]),
        (ORDER, [0, 1, 1]),
        (MATCH, [0, 1]),
        (MATCH, [0, 1, 3]),
        (MATCH, [NOT_PLACED, 1, 2]),
        (MATCH, [2, 2, 2]),
        (SORT, [0, 1, 1]),
        (SORT, [0, 1, 1, 2]),
        (SORT, [0, 1, 1, NOT_PLACED]),
    ],
)
def test_impossible_or_unfinished_placements_are_rejected(content, placements):
    with pytest.raises(ValueError):
        content.check_placements(placements)


# --- Ratings --------------------------------------------------------------------------------------


def test_puzzle_rating_follows_the_one_retry_rule():
    assert puzzle_rating(attempt=1, all_right=True) == Rating.GOOD
    assert puzzle_rating(attempt=1, all_right=False) is None
    assert puzzle_rating(attempt=2, all_right=True) == Rating.HARD
    assert puzzle_rating(attempt=2, all_right=False) == Rating.AGAIN


@pytest.mark.parametrize("attempt", [0, 3, -1])
def test_puzzle_rating_rejects_other_attempts(attempt):
    with pytest.raises(ValueError):
        puzzle_rating(attempt, all_right=True)
