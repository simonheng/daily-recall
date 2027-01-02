"""Free text: a question the user answers in a sentence or two, graded by the LLM.

The class is empty because this is the normal card: a question, an answer and a quote are all it needs.
The prompt also makes the multiple-choice cards: GENERATION_PROMPT in quiz/llm/card_prompts.py.

What the user types is compared with the card's answer, so the LLM judges the answer of a new card, and
shortens one that holds more than the question asks for. The app only takes the shorter answer when it is a
clean cut of the old one.
"""

import re
from dataclasses import dataclass

from quiz.llm.base import LLMProvider
from quiz.llm.schemas import TEXT, YES_OR_NO, object_with
from quiz.notes.texts import one_line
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

SENTENCE_END_MARKS = ".!?…"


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
    """Ask the LLM for the answer without what was not asked for.

    None when its reply is not a clean cut of the answer, which the card then keeps as it is.

    Raises LLMError when the LLM fails.
    """
    user_prompt = SHORTEN_USER_PROMPT.format(question=question, answer=answer, not_asked=not_asked)
    response = provider.complete_json(SHORTEN_SYSTEM_PROMPT, user_prompt, SHORTEN_SCHEMA)
    shorter = response.get("answer")
    if not isinstance(shorter, str) or not _is_clean_cut(answer, shorter):
        return None
    return one_line(shorter)


def _is_clean_cut(answer: str, shorter: str) -> bool:
    """Is `shorter` the answer with just one whole part left out, and not its start?

    A model that cuts elsewhere leaves a broken sentence, or loses half of what was asked for.
    """
    words, kept_words = _words(answer), _words(shorter)
    cut_length = len(words) - len(kept_words)
    if not kept_words or cut_length <= 0:
        return False
    # When words are repeated, the words left out can be in more than one place. Any of them will do.
    return any(
        words[:start] + words[start + cut_length :] == kept_words
        and _is_whole_part(answer, start, start + cut_length)
        for start in range(1, len(kept_words) + 1)
    )


def _is_whole_part(answer: str, start: int, end: int) -> bool:
    """Do the words from number `start` up to `end` start at a comma, a semicolon or "and", stay within one
    sentence, and run to the end of the answer or to the next comma?

    "and" is English only: in other languages only commas and semicolons count, so fewer answers are cut.
    """
    words = _words(answer)
    # What stands before each word, and after the last one.
    gaps = re.split(r"\w+", answer.casefold())

    starts_at_and = words[start] == "and" and gaps[start][-1].isspace()
    if not starts_at_and and not _is_break(gaps[start], ",;"):
        return False
    # Any full stop may end a sentence here, also one of an abbreviation: then the answer just stays whole.
    if any(_is_break(gap, SENTENCE_END_MARKS) for gap in gaps[start:end]):
        return False
    if end == len(words):
        return True
    passes_a_comma = any(_is_break(gap, ",") for gap in gaps[start + 1 : end])
    return _is_break(gaps[end], ",") and not passes_a_comma


def _is_break(gap: str, marks: str) -> bool:
    """A mark without a space breaks nothing, as in "10,000"."""
    return any(mark in gap for mark in marks) and any(character.isspace() for character in gap)


def _words(text: str) -> list[str]:
    """Without case and punctuation."""
    return re.findall(r"\w+", text.casefold())
