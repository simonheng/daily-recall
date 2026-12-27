"""Multiple choice: a question with four options. Right is Good, wrong is Again.

The class is empty: all this type adds to a normal card is its options, and those are in the column
`Card.choices`, so there is no content. The checks of the options are in quiz/cards/, and the prompt, which
also makes the free-text cards, is GENERATION_PROMPT in quiz/llm/card_prompts.py.
"""

from quiz.question_types.base import QuestionType
from quiz.question_types.kinds import Kind

MULTIPLE_CHOICE_COUNT = 4


class MultipleChoice(QuestionType):
    kind = Kind.MULTIPLE_CHOICE
    label = "Multiple choice"
