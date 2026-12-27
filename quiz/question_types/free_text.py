"""Free text: a question the user answers in a sentence or two, graded by the LLM.

The class is empty because this is the normal card: a question, an answer and a quote are all it needs.
The prompt also makes the multiple-choice cards: GENERATION_PROMPT in quiz/llm/card_prompts.py.
"""

from quiz.question_types.base import TypedQuestion
from quiz.question_types.kinds import Kind


class FreeText(TypedQuestion):
    kind = Kind.FREE_TEXT
    label = "Free text"
