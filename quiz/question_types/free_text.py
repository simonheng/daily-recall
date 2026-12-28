"""Free text: a question the user answers in a sentence or two, graded by the LLM.

The class is empty because this is the normal card: a question, an answer and a quote are all it needs.
The prompt also makes the multiple-choice cards: GENERATION_PROMPT in quiz/llm/card_prompts.py.

What the user types is compared with the card's answer, so the LLM judges the answer of a new card, and
shortens one that holds more than the question asks for.
"""

import re
from dataclasses import dataclass

from quiz.llm.base import LLMProvider
from quiz.llm.schemas import TEXT, YES_OR_NO, object_with
from quiz.question_types.base import TypedQuestion
from quiz.question_types.kinds import Kind

ANSWER_CHECK_SYSTEM_PROMPT = """\
You check a quiz card. A reader's answer is compared with the card's answer, so everything in it must be \
asked for by the question.
- "not_asked": the words of the answer that are about something else than the question names. Think of each \
verb in the answer: does it say something about the subject of the question? Otherwise "nothing".
- "answers": true only if the answer gives what the question asks for. A "why" needs a reason, "how did it \
change" needs the change, "what conditions" needs the conditions.
- "good": true only if "not_asked" is "nothing" and "answers" is true.
Answer in JSON."""

# Without the section of the notes, on purpose: with the notes in view the model finds everything in the same
# sentence fitting, and missed the bad cards.
ANSWER_CHECK_USER_PROMPT = """\
Question: {question}
Answer: {answer}

Check this card."""

# The verdict "good" comes last, so that the model has thought before it decides.
ANSWER_CHECK_SCHEMA = object_with(not_asked=TEXT, answers=YES_OR_NO, good=YES_OR_NO)

SHORTEN_SYSTEM_PROMPT = """\
You shorten the answer on a quiz card: it holds something the question does not ask for.
- "answer": the card's answer without the words to leave out. Keep all the other words as they are, and add \
nothing. Only make it a correct sentence again.
Answer in JSON."""

SHORTEN_USER_PROMPT = """\
Question: {question}
Answer: {answer}
Leave out: {not_asked}"""

SHORTEN_SCHEMA = object_with(answer=TEXT)

# The ways the model says in "not_asked" that nothing is extra, as _words() reads them: "", "nothing", "none"
# and "n/a".
NOTHING_EXTRA = ([], ["nothing"], ["none"], ["n", "a"])


class FreeText(TypedQuestion):
    kind = Kind.FREE_TEXT
    label = "Free text"


@dataclass(frozen=True)
class AnswerCheck:
    good: bool
    answers: bool
    # What the answer holds that was not asked for, or "".
    not_asked: str

    @property
    def fits_as_it_is(self) -> bool:
        # "good" alone is not enough: the model can contradict itself.
        return self.good and self.answers and not self.not_asked

    @property
    def can_be_shortened(self) -> bool:
        return self.answers and self.not_asked != ""

    @property
    def problem(self) -> str:
        problems = []
        if self.not_asked:
            problems.append(f"not asked for: {self.not_asked}")
        if not self.answers:
            problems.append("does not answer the question")
        return "; ".join(problems) or "no clear yes"


def check_answer(provider: LLMProvider, question: str, answer: str) -> AnswerCheck:
    """Ask the LLM about the answer of a new card.

    Anything but a clear yes is a no. Raises LLMError when the LLM fails.
    """
    user_prompt = ANSWER_CHECK_USER_PROMPT.format(question=question, answer=answer)
    verdict = provider.complete_json(ANSWER_CHECK_SYSTEM_PROMPT, user_prompt, ANSWER_CHECK_SCHEMA)
    not_asked = str(verdict.get("not_asked") or "").strip()
    return AnswerCheck(
        good=verdict.get("good") is True,
        answers=verdict.get("answers") is True,
        not_asked="" if _words(not_asked) in NOTHING_EXTRA else not_asked,
    )


def shorten_answer(provider: LLMProvider, question: str, answer: str, not_asked: str) -> str | None:
    """Ask the LLM for the answer without what was not asked for. None when its reply can't be trusted.

    Raises LLMError when the LLM fails.
    """
    user_prompt = SHORTEN_USER_PROMPT.format(question=question, answer=answer, not_asked=not_asked)
    response = provider.complete_json(SHORTEN_SYSTEM_PROMPT, user_prompt, SHORTEN_SCHEMA)
    shorter = response.get("answer")
    if not isinstance(shorter, str) or not _is_shorter_without_new_words(answer, shorter):
        return None
    return " ".join(shorter.split())


def _is_shorter_without_new_words(answer: str, shorter: str) -> bool:
    """So that nothing can get into a card that was not in its answer before."""
    old_words, new_words = _words(answer), _words(shorter)
    return 0 < len(new_words) < len(old_words) and set(new_words) <= set(old_words)


def _words(text: str) -> list[str]:
    """Without case and punctuation."""
    return re.findall(r"\w+", text.casefold())
