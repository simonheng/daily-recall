"""The list of all question types, and how the app gets from `Card.kind` to the type."""

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.puzzle_checks import PuzzleCheckPrompt
from quiz.models import Card
from quiz.question_types.base import QuestionType
from quiz.question_types.compare_topics import CompareTopics
from quiz.question_types.defend_view import DefendView
from quiz.question_types.free_text import FreeText
from quiz.question_types.kinds import Kind
from quiz.question_types.match_pairs import MatchPairs
from quiz.question_types.multiple_choice import MultipleChoice
from quiz.question_types.order_events import OrderEvents
from quiz.question_types.same_time import SameTime
from quiz.question_types.sort_groups import SortGroups
from quiz.question_types.spot_mistake import SpotMistake
from quiz.question_types.timeline_order import TimelineOrder
from quiz.question_types.who_am_i import WhoAmI

# In the order the settings page shows them. The special types also take turns in this order.
QUESTION_TYPES: list[type[QuestionType]] = [
    MultipleChoice,
    OrderEvents,
    MatchPairs,
    TimelineOrder,
    SameTime,
    SortGroups,
    SpotMistake,
    FreeText,
    WhoAmI,
    CompareTopics,
    DefendView,
]


def require_complete(question_type: type[QuestionType]) -> None:
    """Stop the app at its start when a type lacks something it must have."""
    missing = [name for name in ("kind", "label") if not hasattr(question_type, name)]
    # Python itself only refuses these when an object is made, which would be in the middle of a quiz.
    missing += sorted(question_type.__abstractmethods__)
    if missing:
        raise TypeError(f"The question type {question_type.__name__} has no {', '.join(missing)}.")


for _question_type in QUESTION_TYPES:
    require_complete(_question_type)

# The database gives back plain text, which finds these too.
TYPES_BY_KIND: dict[str, type[QuestionType]] = {each.kind: each for each in QUESTION_TYPES}
KIND_LABELS: dict[str, str] = {each.kind: each.label for each in QUESTION_TYPES}
LONG_KINDS: list[Kind] = [each.kind for each in QUESTION_TYPES if each.is_long]
TIMELINE_KINDS: list[Kind] = [each.kind for each in QUESTION_TYPES if each.from_timeline]
# The types made one card at a time by generate_special_card, in the order in which sections get them.
SPECIAL_PROMPTS: dict[str, CardPrompt] = {
    each.kind: each.special_prompt for each in QUESTION_TYPES if each.special_prompt
}
SPECIAL_KINDS: list[str] = list(SPECIAL_PROMPTS)
# The types whose new cards the LLM judges before they are saved.
PUZZLE_CHECKS: dict[str, PuzzleCheckPrompt] = {
    each.kind: each.puzzle_check for each in QUESTION_TYPES if each.puzzle_check
}


def load_content(card: Card) -> QuestionType:
    """The card's content as an object of its question type."""
    # A type without content has no column value, and ignores whatever an old row might hold.
    return TYPES_BY_KIND[card.kind].model_validate(card.content or {})
