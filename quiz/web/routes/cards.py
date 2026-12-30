"""Edit or remove a single card, from the topic's card list, the results of a search or during the quiz, and
put back a card that was removed or set aside.

The edit form takes the place of what it was opened from. `origin` says what that is:

- "topic": the card's row in the topic's list. Save shows the new row.
- "search": the card's row in the results of the search on the page Topics. Save shows the new row. Remove
  and Put back show the row again too, in its new state.
- "question": the card tools below a question in the quiz. Save shows the question again with the new texts.
- "answer": the card tools below an answer in the quiz. Save only brings back the tools, because the answer
  may still have to be rated.

Cancel brings back what was there before the form opened.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from quiz.cards.editing import CardEdit, CardEditError, card_edit_from, update_card
from quiz.library import count_active_cards, put_card_back, remove_card
from quiz.models import Card
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import load_content
from quiz.web.helpers import get_or_404, htmx_redirect, open_db, templates
from quiz.web.routes.topics import note_lists_context

router = APIRouter()

QuizOrigin = Literal["question", "answer"]
# Where a card has a row, with its buttons.
RowOrigin = Literal["topic", "search"]
Origin = Literal["topic", "search", "question", "answer"]


@router.get("/cards/{card_id}/edit")
def edit_card_form(request: Request, card_id: int, origin: Origin = "topic") -> Response:
    with open_db(request) as db:
        card = get_or_404(db, Card, card_id)
        return render_edit_form(request, card, origin, card_edit_from(card))


@router.post("/cards/{card_id}")
def save_card(
    request: Request,
    card_id: int,
    question: Annotated[str, Form()] = "",
    answer: Annotated[str, Form()] = "",
    choices: Annotated[list[str] | None, Form()] = None,
    texts: Annotated[list[str] | None, Form()] = None,
    origin: Annotated[Origin, Form()] = "topic",
) -> Response:
    """Save the edit form. `texts` are the fields for the card's content, in the order of the form."""
    with open_db(request) as db:
        card = get_or_404(db, Card, card_id)
        labelled_texts = label_texts(card, texts or [])
        edit = CardEdit(question=question, answer=answer, choices=choices or [], texts=labelled_texts)
        try:
            update_card(db, card, edit)
        except CardEditError as error:
            return render_edit_form(request, card, origin, edit, error=str(error))

        if origin == "question":
            return htmx_redirect("/quiz")
        if origin == "answer":
            return render_card_tools(request, card, origin, is_saved=True)
        if origin == "search":
            return render_found_card(request, card)
        return render_card_row(request, card)


@router.get("/cards/{card_id}")
def card_before_edit(request: Request, card_id: int, origin: Origin) -> Response:
    """The card as it was before the edit form opened: its row or its tools. Used by Cancel."""
    with open_db(request) as db:
        card = get_or_404(db, Card, card_id)
        if origin == "topic":
            return render_card_row(request, card)
        if origin == "search":
            return render_found_card(request, card)
        return render_card_tools(request, card, origin)


@router.post("/cards/{card_id}/remove")
def remove_card_from_quizzes(request: Request, card_id: int, origin: RowOrigin = "topic") -> Response:
    """Suspend the card. On the topic page the empty response makes HTMX drop its row from the list. In the
    results of a search the row stays, and says that the card is removed.
    """
    with open_db(request) as db:
        card = get_or_404(db, Card, card_id)
        remove_card(db, card)
        if origin == "search":
            return render_found_card_and_count(request, db, card)
    return Response("")


@router.post("/cards/{card_id}/put-back")
def put_card_back_in_quizzes(request: Request, card_id: int, origin: RowOrigin = "topic") -> Response:
    """Put a card that was removed or set aside back into the quizzes.

    In the results of a search the answer is the card's row. On the topic page it holds only parts that go to
    other places: the lists of notes and cards, and the number of left-out cards. Nothing is left for the
    card's row in the left-out list, so HTMX drops it.
    """
    with open_db(request) as db:
        card = get_or_404(db, Card, card_id)
        put_card_back(db, card)
        if origin == "search":
            return render_found_card_and_count(request, db, card)
        context = {**note_lists_context(db, card.topic), "is_update": True}
        return templates.TemplateResponse(request, "partials/card_put_back.html", context)


def label_texts(card: Card, texts: list[str]) -> dict[str, str]:
    """Put the labels of the form's fields back on the submitted texts."""
    labels = list(card_edit_from(card).texts)
    if len(texts) != len(labels):
        raise HTTPException(status_code=422, detail="The form does not fit this card.")
    return dict(zip(labels, texts, strict=True))


def render_edit_form(
    request: Request, card: Card, origin: Origin, edit: CardEdit, error: str = ""
) -> Response:
    content = load_content(card)
    context = {
        "card": card,
        "origin": origin,
        "edit": edit,
        "is_multiple_choice": card.kind == Kind.MULTIPLE_CHOICE,
        "fixed_texts": content.fixed_texts(),
        "has_answer_field": content.solution() is None,
        "error": error,
    }
    return templates.TemplateResponse(request, "partials/card_edit_form.html", context)


def render_card_row(request: Request, card: Card) -> Response:
    context = {"card": card, "origin": "topic"}
    return templates.TemplateResponse(request, "partials/card_row.html", context)


def render_found_card(request: Request, card: Card) -> Response:
    """The row of a card in the results of a search."""
    context = {"card": card, "content": load_content(card)}
    return templates.TemplateResponse(request, "partials/found_card.html", context)


def render_found_card_and_count(request: Request, db: Session, card: Card) -> Response:
    """The row after Remove or Put back, which change how many cards the topic has."""
    context = {
        "card": card,
        "content": load_content(card),
        "card_count": count_active_cards(db, card.topic_id),
    }
    return templates.TemplateResponse(request, "partials/found_card_and_count.html", context)


def render_card_tools(request: Request, card: Card, origin: QuizOrigin, is_saved: bool = False) -> Response:
    context = {"card": card, "origin": origin, "is_saved": is_saved}
    return templates.TemplateResponse(request, "partials/quiz_card_tools.html", context)
