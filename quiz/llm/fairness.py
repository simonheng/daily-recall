"""Is a new typed question fair? When another answer is right too, a reader who knows the subject well is
marked wrong.

The card maker says which questions it suspects, the answer checker grades that other answer as it would grade
the reader's, and the card maker rewrites an unfair question. The other answer may come from what the model
knows besides the notes. It never gets into a card.

Not in quiz/question_types/free_text.py, because it needs quiz/cards/ and card_requests.py, which a question
type may not use.
"""

import logging
from dataclasses import dataclass

from quiz.cards.checks import GeneratedCard
from quiz.llm.base import LLMProvider
from quiz.llm.card_prompts import MAX_CARDS_PER_SECTION
from quiz.llm.card_requests import checked_free_text_card
from quiz.llm.grading import grade_answer
from quiz.llm.numbered_cards import CARD_NUMBER, cards_user_prompt, items_by_position
from quiz.llm.schemas import TEXT, YES_OR_NO, list_of, object_with

logger = logging.getLogger(__name__)

# Wrapped as they were when they were tried, so some lines are long.
SUSPECT_SYSTEM_PROMPT = """\
You check quiz questions that were made from someone's reading notes. The reader answers from memory, without the
notes, and is marked wrong when the answer differs in meaning from the card's answer. A question is unfair when
someone who knows the subject well could give a different answer that is also right, and nothing in the question shows
that the card wants another one. Another wording of the same answer, or a less complete one, does not count. A question
that names its source ("according to the book") or points at one aspect is fair.
For every card give its "number", "other_answer": the best different answer that is also right, written as a reader
would type it, in one short sentence, or "none", and "unfair": true only if that answer is really as sensible as the card's.
Answer in JSON, for example: {"cards": [{"number": "1", "other_answer": "none", "unfair": false}]}"""  # noqa: E501

SUSPECT_SCHEMA = object_with(
    cards=list_of(
        object_with(number=CARD_NUMBER, other_answer=TEXT, unfair=YES_OR_NO),
        max_items=MAX_CARDS_PER_SECTION,
    )
)

# What "other_answer" says when there is none, without case and full stop.
NO_OTHER_ANSWER = ("", "none")

REWRITE_SYSTEM_PROMPT = """\
You improve one quiz question that was made from someone's reading notes. It is too open: besides the card's answer
another answer is right too, so a reader who knows the subject is marked wrong. Write a question to which only the
notes' answer is right.
- Ask for the exact thing the notes tell: name the place, the person, the object or the aspect it is about.
- Keep what makes the card worth remembering: test the same idea, not just a name or a word from it.
- Do not give the answer away: someone who knows nothing about the subject can't guess it from the question. Do not
  mention the notes or the other answer.
- Keep it short and simple, as one person would ask another.
- The question is clear on its own, weeks later, and asks one thing.
- "answer" says what the new question asks for and nothing more. Everything in it is in the notes. It may be shorter
  than the old answer.
- "source_quote" is the passage of the notes that has the new answer, copied word for word.
- Write in the language of the notes.
- When no such question is possible, or it would only ask for something trivial, "possible" is false.
Answer in JSON, for example: {"possible": true, "question": "...", "answer": "...", "source_quote": "..."}"""  # noqa: E501

REWRITE_USER_PROMPT = """\
Title: {topic_title}

<notes>
{section}
</notes>

Passage: {passage}
Question: {question}
Answer: {answer}
Other answer that is right too: {other_answer}"""

REWRITE_SCHEMA = object_with(possible=YES_OR_NO, question=TEXT, answer=TEXT, source_quote=TEXT)


@dataclass(frozen=True)
class QuestionCheck:
    """What came of a suspected question. With neither of the two it is fair as it is."""

    rewritten_card: GeneratedCard | None = None
    # Right too, and no better question was found: leave the card out.
    other_answer: str = ""


def find_other_answers(
    card_maker: LLMProvider, topic_title: str, cards: list[GeneratedCard]
) -> dict[int, str]:
    """The positions in `cards` of the questions that may have another right answer, each with that answer.

    A card that the model's answer skips is not one of them. Raises LLMError when the LLM fails, or when its
    answer does not fit the cards.
    """
    user_prompt = cards_user_prompt(topic_title, cards)
    response = card_maker.complete_json(SUSPECT_SYSTEM_PROMPT, user_prompt, SUSPECT_SCHEMA)

    other_answers = {}
    for position, item in items_by_position(response, len(cards)).items():
        other_answer = str(item.get("other_answer") or "").strip()
        is_an_answer = other_answer.casefold().removesuffix(".") not in NO_OTHER_ANSWER
        if item.get("unfair") is True and is_an_answer:
            other_answers[position] = other_answer
    return other_answers


def check_question(
    card_maker: LLMProvider,
    answer_checker: LLMProvider,
    topic_title: str,
    section: str,
    card: GeneratedCard,
    other_answer: str,
) -> QuestionCheck:
    """Grade the other answer to a suspected card, and rewrite the question when it is not accepted.

    The new card gets one round of the same checks. Raises LLMError when an LLM fails.
    """
    if _is_accepted(answer_checker, card, other_answer):
        return QuestionCheck()

    rewritten_card = _rewrite(card_maker, topic_title, section, card, other_answer)
    if rewritten_card is None:
        # scripts/eval_generation.py looks for log messages that start with "No fair question".
        logger.info("No fair question could be made instead of %r", card.question)
        return QuestionCheck(other_answer=other_answer)

    new_other_answer = find_other_answers(card_maker, topic_title, [rewritten_card]).get(0)
    if new_other_answer is None or _is_accepted(answer_checker, rewritten_card, new_other_answer):
        return QuestionCheck(rewritten_card=rewritten_card)

    # Starts the same way, for scripts/eval_generation.py.
    logger.info(
        "No fair question: the new one, %r, has another right answer too: %r",
        rewritten_card.question,
        new_other_answer,
    )
    return QuestionCheck(other_answer=other_answer)


def _is_accepted(answer_checker: LLMProvider, card: GeneratedCard, other_answer: str) -> bool:
    """Would a reader who types the other answer be marked right?"""
    grade = grade_answer(answer_checker, card.question, card.answer, card.source_quote, other_answer)
    return grade.verdict == "correct"


def _rewrite(
    card_maker: LLMProvider, topic_title: str, section: str, card: GeneratedCard, other_answer: str
) -> GeneratedCard | None:
    """A new card for the same section that only the notes' answer should fit, or None."""
    user_prompt = REWRITE_USER_PROMPT.format(
        topic_title=topic_title,
        section=section,
        passage=card.source_quote,
        question=card.question,
        answer=card.answer,
        other_answer=other_answer,
    )
    response = card_maker.complete_json(REWRITE_SYSTEM_PROMPT, user_prompt, REWRITE_SCHEMA)
    if response.get("possible") is not True:
        return None
    return checked_free_text_card(card_maker, response, section)
