"""Is a new card complete, and are all its quotes really in the notes?

A quote may differ a little from the notes, because models slip when they copy. A card still only shows the
words of the notes: when the model changed one, it gets the whole sentence of the notes instead.

A raw card is the JSON of one card, as the language model writes it or as scripts/import_cards.py reads it.
`validate_generated_card` turns it into a `GeneratedCard`, or says why it can't be used. What the content of
each question type must look like, and what else is checked for it alone, is in its file in
quiz/question_types/.

The one card without a quote is an AI-chosen one, with a fact from the internet, which
`validate_ai_chosen_card` checks: instead of notes it needs a page that the search found.
"""

from dataclasses import dataclass

from pydantic import ValidationError

from quiz.notes.texts import passage_quoted
from quiz.question_types.base import QuestionType, first_problem
from quiz.question_types.kinds import Kind
from quiz.question_types.multiple_choice import MULTIPLE_CHOICE_COUNT
from quiz.question_types.registry import TYPES_BY_KIND


@dataclass
class GeneratedCard:
    kind: str
    question: str
    answer: str
    choices: list[str] | None
    source_quote: str
    # What goes into Card.content. None for kinds that store nothing of their own.
    content: dict | None = None
    # Something in the content is from the internet, not from the notes. See Card.ai_chosen.
    ai_chosen: bool = False


@dataclass
class CardCheck:
    """The outcome of checking one card: either a valid card, or the reason it was rejected."""

    card: GeneratedCard | None
    problem: str = ""


class InvalidCardError(Exception):
    """The card can't be used. The message says why, in plain words."""


@dataclass
class AiChosenCard:
    question: str
    answer: str
    choices: list[str]
    explanation: str
    web_url: str
    web_title: str


def validate_generated_card(raw_card: object, section: str, other_section: str = "") -> CardCheck:
    """Check a card of any kind, given as JSON: is it complete, and are all its quotes in the notes?

    `other_section` is only for compare_topics: the notes of the second topic. Never raises, whatever the LLM
    came up with. docs/QUESTION-TYPES.md describes the JSON.
    """
    try:
        return CardCheck(card=_checked_card(raw_card, section, other_section))
    except InvalidCardError as error:
        return CardCheck(card=None, problem=str(error))


def _checked_card(raw_card: object, section: str, other_section: str) -> GeneratedCard:
    if not isinstance(raw_card, dict):
        raise InvalidCardError("the card is not a JSON object")
    raw_kind = raw_card.get("kind")
    if raw_kind not in list(Kind):
        raise InvalidCardError(f"unknown kind {raw_kind!r}")
    kind = Kind(raw_kind)

    question_type = TYPES_BY_KIND[kind]
    question = _clean_text(raw_card.get("question")) or question_type.standard_question
    if not question:
        raise InvalidCardError("the question is missing")

    content = _checked_content(question_type, raw_card.get("content"))
    answer = content.solution() or _required_text(raw_card, "answer")
    quotes = content.quotes() or [_required_text(raw_card, "source_quote")]

    choices = content.choices()
    if kind == Kind.MULTIPLE_CHOICE:
        choices = _checked_choices(raw_card.get("choices"))
        answer = _choice_meant(answer, choices)

    passages = _passages_in(section, quotes, "the notes")
    other_passages = _passages_in(other_section, content.other_quotes(), "the other topic's notes")
    problem = content.problem_in_new_card(answer, section, other_section)
    if problem:
        raise InvalidCardError(problem)
    content = content.with_quotes(passages).with_other_quotes(other_passages)

    return GeneratedCard(
        kind=kind,
        question=question,
        answer=answer,
        choices=choices,
        source_quote="\n".join(passages),
        content=content.model_dump() or None,
    )


def validate_ai_chosen_card(raw_card: object, page_titles: dict[str, str]) -> AiChosenCard:
    """Check a card with a fact from the internet, given as JSON: is it complete, and is its page one that the
    search found? `page_titles` has the title of every such page by its address. Raises InvalidCardError.
    """
    if not isinstance(raw_card, dict):
        raise InvalidCardError("the card is not a JSON object")
    question = _required_text(raw_card, "question")
    choices = _checked_choices(raw_card.get("choices"))
    answer = _choice_meant(_required_text(raw_card, "answer"), choices)
    explanation = _required_text(raw_card, "explanation")

    web_url = _required_text(raw_card, "page_url")
    if problem := problem_with_page(web_url, page_titles):
        raise InvalidCardError(problem)

    return AiChosenCard(
        question=question,
        answer=answer,
        choices=choices,
        explanation=explanation,
        web_url=web_url,
        web_title=_clean_text(page_titles[web_url]),
    )


def problem_with_page(web_url: str, page_titles: dict[str, str]) -> str:
    """Why can't this address, from a model that searched, be a link of the app? "" when it can.
    `page_titles` has the title of every page that the search found, by its address.
    """
    # Exactly: a model can make up an address that looks right. The title is not taken from it either.
    if web_url not in page_titles:
        return f"this page is not one that the search found: {web_url}"
    # The address becomes a link on a page of the app.
    if not web_url.startswith(("http://", "https://")):
        return f"the address of the page does not start with http or https: {web_url}"
    return ""


def _passages_in(notes: str, quotes: list[str], name_of_notes: str) -> list[str]:
    """What the card shows for each quote. All of them must be in the notes."""
    passages = []
    for quote in quotes:
        passage = passage_quoted(quote, notes)
        if passage is None:
            raise InvalidCardError(f"this quote is not in {name_of_notes}: {quote}")
        passages.append(passage)
    return passages


def _checked_content(question_type: type[QuestionType], raw_content: object) -> QuestionType:
    """The content as an object of its question type."""
    # A type without content ignores what the model may have sent.
    if not question_type.model_fields:
        return question_type()
    if not isinstance(raw_content, dict):
        raise InvalidCardError("the content is missing or not a JSON object")
    try:
        return question_type.model_validate(raw_content)
    except ValidationError as error:
        raise InvalidCardError(_problem_with_place(error)) from error


def _problem_with_place(error: ValidationError) -> str:
    """What is wrong with the content and where, such as "events.1.quote: Field required"."""
    place = ".".join(str(part) for part in error.errors()[0]["loc"])
    problem = first_problem(error)
    return f"{place}: {problem}" if place else problem


def _checked_choices(raw_choices: object) -> list[str]:
    choices = [_clean_text(choice) for choice in raw_choices] if isinstance(raw_choices, list) else []
    different_choices = {_comparable_choice(choice) for choice in choices} - {""}
    if len(choices) != MULTIPLE_CHOICE_COUNT or len(different_choices) != MULTIPLE_CHOICE_COUNT:
        raise InvalidCardError(f"multiple choice needs exactly {MULTIPLE_CHOICE_COUNT} different choices")
    return choices


def _choice_meant(answer: str, choices: list[str]) -> str:
    """The choice that is the answer, in its own words: the app compares the tapped choice with the answer."""
    for choice in choices:
        if _comparable_choice(choice) == _comparable_choice(answer):
            return choice
    raise InvalidCardError("the answer is not one of the choices")


def _comparable_choice(choice: str) -> str:
    """Models often end the answer with a full stop and not the choice, or the other way round."""
    return choice.casefold().removesuffix(".").strip()


def _required_text(raw_card: dict, field: str) -> str:
    text = _clean_text(raw_card.get(field))
    if not text:
        raise InvalidCardError(f"the {field} is missing")
    return text


def _clean_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()
