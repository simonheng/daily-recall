"""The rating of the tap questions with one retry: order, match, timeline, sort and spot the mistake."""

from quiz.models import Rating

FIRST_ATTEMPT = 1
RETRY_ATTEMPT = 2


def puzzle_rating(attempt: int, all_right: bool) -> int | None:
    """The rating after an attempt (1 is the first try, 2 the retry). None means: offer the retry."""
    if attempt not in (FIRST_ATTEMPT, RETRY_ATTEMPT):
        raise ValueError(f"The attempt must be 1 or 2, not {attempt}.")

    if attempt == FIRST_ATTEMPT:
        return Rating.GOOD if all_right else None
    return Rating.HARD if all_right else Rating.AGAIN
