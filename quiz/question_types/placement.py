"""What order, match, timeline and sort have in common: things are put in places, with one retry.

A place is a position in the order, an item to match, a time or a statement to sort. A choice is the
event, the match, the name or the group put there. Places and choices are known by their index, so an
answer is a list with one choice per place: `placements[place] == choice`.

Every tap is a round trip, so an answer in progress (`PuzzleState`) travels in hidden form fields. The page
only offers possible moves. A form can hold anything, though, so everything that comes in is checked, and
impossible values raise a ValueError.
"""

import random
from abc import abstractmethod
from dataclasses import dataclass, field
from typing import ClassVar

from quiz.models import Card
from quiz.question_types.base import QuestionType, WebPage
from quiz.question_types.one_retry import FIRST_ATTEMPT, RETRY_ATTEMPT

# Marks a place that is still empty while the user is answering.
NOT_PLACED = -1


class PlacementQuestion(QuestionType):
    """The base of order, match, timeline and sort. A new type like these fills in the abstract methods."""

    # True when one choice can go in several places. The places are then shuffled, and not the choices.
    choices_can_repeat: ClassVar[bool] = False
    # True when the next choice goes to the place that was just emptied, not to the first empty one.
    emptied_place_is_next: ClassVar[bool] = False

    @abstractmethod
    def quotes(self) -> list[str]:
        """One quote per place."""

    @abstractmethod
    def with_quotes(self, quotes: list[str]) -> "PlacementQuestion": ...

    @abstractmethod
    def editable_texts(self) -> dict[str, str]: ...

    @abstractmethod
    def with_texts(self, texts: dict[str, str]) -> "PlacementQuestion": ...

    @abstractmethod
    def place_texts(self) -> list[str]: ...

    @abstractmethod
    def choice_texts(self) -> list[str]: ...

    @abstractmethod
    def right_placements(self) -> list[int]:
        """For each place: the index of the right choice."""

    def web_page_of_place(self, place: int) -> WebPage | None:
        """The page on the internet that says what is at this place, or None when it is from the notes."""
        return None

    def answer_line(self, place: str, choice: str) -> str:
        """One line of an answer, such as "Ashur → the first capital"."""
        return f"{place} → {choice}"

    def solution(self) -> str:
        return self.answer_text(self.right_placements())

    def answer_text(self, placements: list[int]) -> str:
        """A complete answer in words, one line per place."""
        choices = self.choice_texts()
        lines = [
            self.answer_line(place, choices[choice])
            for place, choice in zip(self.place_texts(), placements, strict=True)
        ]
        return "\n".join(lines)

    def check_placements(self, placements: list[int]) -> list[bool]:
        """Which placements are right, for a complete answer. Raises ValueError when it can't be one."""
        self.require_possible_placements(placements)
        if NOT_PLACED in placements:
            raise ValueError(f"Every placement must be from 0 to {len(self.choice_texts()) - 1}.")

        solution = self.right_placements()
        return [placed == right for placed, right in zip(placements, solution, strict=True)]

    def require_possible_placements(self, placements: list[int]) -> None:
        """Like check_placements, but places may still be empty."""
        if len(placements) != len(self.place_texts()):
            raise ValueError("The number of places is wrong.")

        chosen = [choice for choice in placements if choice != NOT_PLACED]
        if any(choice not in range(len(self.choice_texts())) for choice in chosen):
            raise ValueError("There is no such choice.")
        if not self.choices_can_repeat and len(set(chosen)) < len(chosen):
            raise ValueError("Something was placed twice.")

    def first_step(self, card: Card) -> dict:
        """What the page shows before anything was placed."""
        nothing_placed = [NOT_PLACED] * len(self.place_texts())
        return self.step(card, PuzzleState(self, nothing_placed))

    def step(self, card: Card, puzzle: "PuzzleState", active_place: int | None = None) -> dict:
        """What the page shows. The next choice goes to `active_place`, by default the first empty one."""
        places = self.place_texts()
        choices = self.choice_texts()
        place_order = list(range(len(places)))
        choice_order = list(range(len(choices)))
        # With the review count in the seed, the items are shuffled again each time the card comes up.
        shuffle_seed = f"{card.id}-{card.review_count}"
        if self.choices_can_repeat:
            place_order = shuffled_order(len(places), shuffle_seed)
        else:
            choice_order = shuffled_order(len(choices), shuffle_seed)

        return {
            "puzzle": puzzle,
            "places": places,
            "choices": choices,
            "place_order": place_order,
            "choice_order": choice_order,
            "active_place": puzzle.next_empty_place if active_place is None else active_place,
        }


# --- An answer in progress ------------------------------------------------------------------------


@dataclass
class PuzzleState:
    question: PlacementQuestion
    # One choice per place, NOT_PLACED where nothing was chosen yet.
    placements: list[int]
    # The complete first try. Empty while the user is still on it.
    first_try: list[int] = field(default_factory=list)

    @property
    def attempt(self) -> int:
        return RETRY_ATTEMPT if self.first_try else FIRST_ATTEMPT

    @property
    def locked(self) -> list[bool]:
        """Which places were right on the first try, so they can't be changed any more."""
        if not self.first_try:
            return [False] * len(self.placements)
        return self.question.check_placements(self.first_try)

    @property
    def is_complete(self) -> bool:
        return NOT_PLACED not in self.placements

    @property
    def next_empty_place(self) -> int | None:
        if self.is_complete:
            return None
        return self.placements.index(NOT_PLACED)


@dataclass
class SolvedItem:
    """One line of the solution, with how it went, for the answer page."""

    text: str
    quote: str
    is_right: bool
    was_right_first_time: bool
    # What the user chose last.
    given_choice: str
    # For a place that is not from the notes: the page that says it.
    web_page: WebPage | None = None


def restore_puzzle(question: PlacementQuestion, placements: list[int], first_try: list[int]) -> PuzzleState:
    """The state sent by the page. Raises ValueError when it can't be one the page produced."""
    puzzle = PuzzleState(question, placements, first_try)
    question.require_possible_placements(placements)
    if first_try:
        require_possible_retry(puzzle)
    return puzzle


def require_possible_retry(puzzle: PuzzleState) -> None:
    locked = puzzle.locked
    if all(locked):
        raise ValueError("There is no retry after a right first try.")
    for place, is_locked in enumerate(locked):
        if is_locked and puzzle.placements[place] != puzzle.first_try[place]:
            raise ValueError("What was right on the first try can't be changed.")


def after_move(puzzle: PuzzleState, place: int, choice: int) -> PuzzleState:
    """The state after putting a choice in a place, or emptying the place when the choice is NOT_PLACED."""
    if place not in range(len(puzzle.placements)):
        raise ValueError("There is no such place.")
    placements = puzzle.placements.copy()
    placements[place] = choice
    return restore_puzzle(puzzle.question, placements, puzzle.first_try)


def second_try(puzzle: PuzzleState) -> PuzzleState:
    """The start of the retry: what was right stays in place, the other places are empty again."""
    results = puzzle.question.check_placements(puzzle.placements)
    kept_placements = [
        choice if is_right else NOT_PLACED
        for choice, is_right in zip(puzzle.placements, results, strict=True)
    ]
    return PuzzleState(puzzle.question, kept_placements, first_try=puzzle.placements)


def solved_items(puzzle: PuzzleState) -> list[SolvedItem]:
    """The solution line by line, compared with the user's complete answer."""
    question = puzzle.question
    places = question.place_texts()
    choices = question.choice_texts()
    quotes = question.quotes()
    solution = question.right_placements()
    results = question.check_placements(puzzle.placements)
    first_results = question.check_placements(puzzle.first_try or puzzle.placements)

    return [
        SolvedItem(
            text=question.answer_line(places[index], choices[solution[index]]),
            quote=quotes[index],
            is_right=results[index],
            was_right_first_time=first_results[index],
            given_choice=choices[puzzle.placements[index]],
            web_page=question.web_page_of_place(index),
        )
        for index in range(len(places))
    ]


def shuffled_order(count: int, seed: str) -> list[int]:
    """The indexes 0 to count - 1 in a random order, but never in their original order (when count > 1).

    The same seed always gives the same order, also after a restart of the app.
    """
    original_order = list(range(count))
    if count <= 1:
        return original_order

    # Seeding with a string does not use hash(), which gives different results in every process.
    generator = random.Random(seed)
    order = original_order.copy()
    while order == original_order:
        generator.shuffle(order)
    return order
