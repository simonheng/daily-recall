"""The tap questions with one retry: order events, match pairs, timeline, sort into groups and spot the
mistake.

Order, match, timeline and sort: every tap sends the placements so far and one move (/quiz/place) and gets the
question back with the move made. "Check" (/quiz/check) appears once everything is placed.

Spot the mistake: every tap on a word is an answer (/quiz/spot).

Right first time is Good, right on the retry is Hard, otherwise Again (see quiz/question_types/one_retry.py).
Nothing is saved until then: a wrong first try only shows the question again, with that try in hidden form
fields.
"""

from typing import Annotated

from fastapi import APIRouter, Form
from fastapi.responses import Response

from quiz.question_types.one_retry import FIRST_ATTEMPT, RETRY_ATTEMPT, puzzle_rating
from quiz.question_types.placement import (
    NOT_PLACED,
    PlacementQuestion,
    after_move,
    restore_puzzle,
    second_try,
    solved_items,
)
from quiz.question_types.spot_mistake import PassageWord, SpotMistake, without_punctuation
from quiz.web.current_question import OpenedQuestion, refuse
from quiz.web.quiz_pages import render_question, render_saved_answer

router = APIRouter()

Placements = Annotated[list[int], Form()]
# Sent only on the retry.
FirstTry = Annotated[list[int] | None, Form()]
# "place:choice", for example "2:0". The choice is -1 (NOT_PLACED) to take something out.
Move = Annotated[str, Form(pattern=r"^[0-9]:(-1|[0-9])$")]


@router.post("/quiz/place")
def place_choice(
    question: OpenedQuestion,
    placements: Placements,
    move: Move,
    first_try: FirstTry = None,
) -> Response:
    """Put a choice in a place or take it out, and show the question again."""
    content = question.must_be(PlacementQuestion)
    place_text, choice_text = move.split(":")
    place, choice = int(place_text), int(choice_text)

    try:
        puzzle = restore_puzzle(content, placements, first_try or [])
        puzzle = after_move(puzzle, place, choice)
    except ValueError as error:
        raise refuse(str(error)) from error
    was_emptied = choice == NOT_PLACED
    active_place = place if was_emptied and content.emptied_place_is_next else None
    return render_question(question, content.step(question.card, puzzle, active_place))


@router.post("/quiz/check")
def check_puzzle(
    question: OpenedQuestion,
    placements: Placements,
    first_try: FirstTry = None,
) -> Response:
    """Check a complete answer: offer the retry, or save the rating and show the solution."""
    content = question.must_be(PlacementQuestion)
    try:
        puzzle = restore_puzzle(content, placements, first_try or [])
        results = content.check_placements(placements)
    except ValueError as error:
        raise refuse(str(error)) from error

    rating = puzzle_rating(puzzle.attempt, all(results))
    if rating is None:
        return render_question(question, content.step(question.card, second_try(puzzle)))

    question.save(rating, content.answer_text(placements))
    details = {
        "is_correct": all(results),
        "is_retry": puzzle.attempt == RETRY_ATTEMPT,
        "items": solved_items(puzzle),
    }
    return render_saved_answer(question, details)


@router.post("/quiz/spot")
def tap_word(
    question: OpenedQuestion,
    word: Annotated[int, Form()],
    first_tap: Annotated[int | None, Form()] = None,
) -> Response:
    """Spot the mistake: `word` and `first_tap` are positions in the passage. `first_tap` was wrong."""
    content = question.must_be(SpotMistake)
    words = content.passage_words()
    if word not in range(len(words)):
        raise refuse("There is no such word.")
    if first_tap is not None and not is_possible_first_tap(first_tap, word, words):
        raise refuse("This can't have been the first try.")

    attempt = FIRST_ATTEMPT if first_tap is None else RETRY_ATTEMPT
    found_mistake = words[word].is_wrong
    rating = puzzle_rating(attempt, found_mistake)
    if rating is None:
        return render_question(question, content.step(first_tap=word))

    tapped_word = without_punctuation(words[word].text)
    question.save(rating, tapped_word)
    details = {
        "is_correct": found_mistake,
        "is_retry": attempt == RETRY_ATTEMPT,
        "tapped_word": tapped_word,
        "passage_parts": content.passage_parts(),
    }
    return render_saved_answer(question, details)


# --- Helpers --------------------------------------------------------------------------------------


def is_possible_first_tap(first_tap: int, word: int, words: list[PassageWord]) -> bool:
    """The first try was a word of the passage, was wrong, and can't be tapped again on the retry."""
    return first_tap in range(len(words)) and not words[first_tap].is_wrong and first_tap != word
