"""Changing a card by hand: what the edit form shows, and what is saved or refused.

The user can change the question, the texts in the card's content and, depending on the kind, the answer and
the choices. Which texts those are, and what a type refuses, is in its file in quiz/question_types/. An edit
that does not make sense is refused with a message for the user, and the card stays as it was. Removing a card
is in quiz.cards.states.

Like quiz.library, `update_card` does not commit; the caller owns the transaction (see quiz.db.session_scope).
"""

from dataclasses import dataclass, field

from pydantic import ValidationError
from sqlalchemy.orm import Session

from quiz.models import Card
from quiz.question_types.base import QuestionType, first_problem
from quiz.question_types.kinds import Kind
from quiz.question_types.multiple_choice import are_four_different_choices
from quiz.question_types.registry import load_content


@dataclass
class CardEdit:
    """What the user typed in the edit form. Which fields count depends on the kind of card."""

    question: str
    # Not for order, match, timeline, same time, sort and spot: their answer is made from `texts`.
    answer: str = ""
    # Only for multiple choice.
    choices: list[str] = field(default_factory=list)
    # The texts of the card's content, by the labels of QuestionType.editable_texts().
    texts: dict[str, str] = field(default_factory=dict)


class CardEditError(Exception):
    """The edit can't be saved. The message is fit to show the user."""


def card_edit_from(card: Card) -> CardEdit:
    """The card as it is now, to fill the edit form."""
    return CardEdit(
        question=card.question,
        answer=card.answer,
        choices=card.choices or [],
        texts=load_content(card).editable_texts(),
    )


def update_card(db: Session, card: Card, edit: CardEdit) -> None:
    """Save an edit, or raise CardEditError and leave the card as it is."""
    question = edit.question.strip()
    answer = edit.answer.strip()
    choices = [choice.strip() for choice in edit.choices]
    content = edited_content(card, edit.texts)

    # Order, match, timeline, same time, sort and spot have no answer of their own: their texts give it.
    answer = content.solution() or answer
    if not question or not answer:
        raise CardEditError("Question and answer can't be empty.")
    if card.kind == Kind.MULTIPLE_CHOICE:
        require_valid_choices(choices, answer)
    problem = content.problem_after_edit(answer)
    if problem:
        raise CardEditError(problem)

    # Everything is checked, so from here on nothing can fail halfway.
    card.question = question
    card.answer = answer
    if card.kind == Kind.MULTIPLE_CHOICE:
        card.choices = choices
    if content.choices():
        card.choices = content.choices()
    # A new dict, because the database layer does not notice changes inside the old one.
    card.content = content.model_dump() or None
    if content.from_timeline:
        # Marked for its years from the internet alone, and an edit can take the last of them away.
        card.ai_chosen = bool(content.web_sources())
    db.flush()


def edited_content(card: Card, texts: dict[str, str]) -> QuestionType:
    try:
        return with_edited_texts(load_content(card), texts)
    except ValueError as error:
        raise CardEditError(str(error)) from error


def with_edited_texts(content: QuestionType, texts: dict[str, str]) -> QuestionType:
    """A copy of the content with new texts, given by the labels of `editable_texts`.

    A label that is missing keeps its text. Raises ValueError with a message fit to show the user.
    """
    new_texts = content.editable_texts() | texts
    for label, text in new_texts.items():
        if not text.strip():
            raise ValueError(f"{label} can't be empty.")

    try:
        return content.with_texts(new_texts)
    except ValidationError as error:
        raise ValueError(first_problem(error)) from error


def require_valid_choices(choices: list[str], answer: str) -> None:
    if not are_four_different_choices(choices):
        raise CardEditError("A multiple-choice card needs four different choices, all filled in.")
    if answer not in choices:
        raise CardEditError("The answer must be exactly one of the four choices.")
