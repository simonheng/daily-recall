"""The names of the question types. The files next to this one have the types themselves.

docs/QUESTION-TYPES.md describes each type.
Not part of base.py: that would be an import circle with quiz/llm/card_prompts.py, which needs Kind.
"""

from enum import StrEnum


# The database gives back plain text and numbers, not enum members: compare with == or in, never with `is`.
# To check what a model sent, write `in list(Kind)`: `in Kind` crashes when the kind is a list.
class Kind(StrEnum):
    """The values of Card.kind, in the order the settings page shows them."""

    MULTIPLE_CHOICE = "multiple_choice"
    ORDER_EVENTS = "order_events"
    MATCH_PAIRS = "match_pairs"
    TIMELINE_ORDER = "timeline_order"
    SAME_TIME = "same_time"
    SORT_GROUPS = "sort_groups"
    SPOT_MISTAKE = "spot_mistake"
    FREE_TEXT = "free_text"
    WHO_AM_I = "who_am_i"
    COMPARE_TOPICS = "compare_topics"
    DEFEND_VIEW = "defend_view"
