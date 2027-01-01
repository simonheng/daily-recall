"""Multiple choice: a question with four options. Right is Good, wrong is Again.

The class is empty: all this type adds to a normal card is its options, and those are in the column
`Card.choices`, so there is no content. The rule that a new card and an edited one share is here, the other
checks of the options are in quiz/cards/, and the prompt, which also makes the free-text cards, is
GENERATION_PROMPT in quiz/llm/card_prompts.py.
"""

from quiz.question_types.base import QuestionType
from quiz.question_types.kinds import Kind

MULTIPLE_CHOICE_COUNT = 4


def are_four_different_choices(choices: list[str]) -> bool:
    """Are there four, all filled in, and no two the same as `comparable_choice` sees them?"""
    different_choices = {comparable_choice(choice) for choice in choices} - {""}
    return len(choices) == MULTIPLE_CHOICE_COUNT and len(different_choices) == MULTIPLE_CHOICE_COUNT


def comparable_choice(choice: str) -> str:
    """Models often end the answer with a full stop and not the choice, or the other way round."""
    return choice.casefold().removesuffix(".").strip()


class MultipleChoice(QuestionType):
    kind = Kind.MULTIPLE_CHOICE
    label = "Multiple choice"
