"""Ask the LLM whether a new puzzle is good: the app's own checks only see its form and its quotes.

A view to defend is checked in the same way, and counts as a puzzle here.

What is asked about one kind of puzzle is with its question type, in quiz/question_types/.
"""

from dataclasses import dataclass

from quiz.llm.base import LLMProvider

SHARED_CHECK_RULES = (
    "You check a quiz puzzle before a reader gets it. Be strict: a puzzle that is unclear, unfair or "
    "pointless must not be used. Go by the notes only. Answer in JSON."
)

PUZZLE_CHECK_USER_PROMPT = """\
Notes:
<section>
{section}
</section>

Puzzle:
Question: {question}
{puzzle}

Check this puzzle."""


@dataclass(frozen=True)
class PuzzleCheckPrompt:
    instructions: str
    # The verdict "good" comes last in it, so that the model has thought before it decides.
    schema: dict

    @property
    def system(self) -> str:
        return f"{SHARED_CHECK_RULES}\n\n{self.instructions}"


@dataclass(frozen=True)
class Verdict:
    good: bool
    reason: str


def check_puzzle(
    provider: LLMProvider, prompt: PuzzleCheckPrompt, question: str, puzzle: str, section: str
) -> Verdict:
    """Ask the LLM whether the puzzle made from this section is good.

    Anything but a clear yes is a no. Raises LLMError when the LLM fails.
    """
    user_prompt = PUZZLE_CHECK_USER_PROMPT.format(section=section, question=question, puzzle=puzzle)
    response = provider.complete_json(prompt.system, user_prompt, prompt.schema)
    return Verdict(good=response.get("good") is True, reason=str(response.get("reason", "")))
