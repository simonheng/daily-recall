"""The settings page: how many questions a day, which question types and which colours."""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from quiz.config import Settings
from quiz.preferences import (
    COLOR_SCHEMES,
    MAX_QUESTIONS_PER_DAY,
    MIN_QUESTIONS_PER_DAY,
    PreferencesError,
    load_color_scheme,
    load_preferences,
    save_preferences,
)
from quiz.question_types.kinds import Kind
from quiz.web.helpers import app_settings, open_db, templates

router = APIRouter()


@router.get("/settings")
def settings_page(request: Request, saved: bool = False) -> Response:
    with open_db(request) as db:
        preferences = load_preferences(db)
        chosen_kinds = [kind for kind in Kind if kind not in preferences.switched_off_kinds]
        return render_settings_page(
            request, preferences.questions_per_day, chosen_kinds, load_color_scheme(db), is_saved=saved
        )


@router.post("/settings")
def save_settings(
    request: Request,
    questions_per_day: Annotated[str, Form()] = "",
    kinds: Annotated[list[str] | None, Form()] = None,
    color_scheme: Annotated[str, Form()] = "",
) -> Response:
    """`kinds` are the ticked types. A browser leaves the field out when none is ticked."""
    chosen_kinds = kinds or []
    with open_db(request) as db:
        try:
            save_preferences(db, questions_per_day, chosen_kinds, list(Kind), color_scheme)
        except PreferencesError as error:
            # Without a known choice the saved one is ticked, so that pressing Save again works.
            chosen_scheme = color_scheme if color_scheme in COLOR_SCHEMES else load_color_scheme(db)
            return render_settings_page(
                request, questions_per_day, chosen_kinds, chosen_scheme, error=str(error)
            )
    return RedirectResponse("/settings?saved=true", status_code=303)


def render_settings_page(
    request: Request,
    questions_per_day: int | str,
    chosen_kinds: list[str],
    chosen_color_scheme: str,
    is_saved: bool = False,
    error: str = "",
) -> Response:
    context = {
        "questions_per_day": questions_per_day,
        "min_questions": MIN_QUESTIONS_PER_DAY,
        "max_questions": MAX_QUESTIONS_PER_DAY,
        "chosen_kinds": chosen_kinds,
        "chosen_color_scheme": chosen_color_scheme,
        "llm_lines": describe_llm(app_settings(request)),
        "anthropic_note": what_anthropic_gets(app_settings(request)),
        "is_saved": is_saved,
        "error": error,
    }
    return templates.TemplateResponse(request, "settings.html", context, status_code=400 if error else 200)


def describe_llm(settings: Settings) -> list[str]:
    """One line when one model does everything, two when another one makes the cards."""
    if settings.uses_two_models():
        return [
            f"Makes the cards: {settings.card_maker().description()}.",
            f"Checks your answers: {settings.answer_checker().description()}.",
        ]
    if settings.answer_checker().provider == "mock":
        return ["None. This is the demo: it makes simple questions and grades by counting words."]
    return [f"{settings.answer_checker().description()}."]


def what_anthropic_gets(settings: Settings) -> str:
    """What leaves the home for Anthropic, or "" when Claude has neither role."""
    makes_cards = settings.card_maker().provider == "anthropic"
    checks_answers = settings.answer_checker().provider == "anthropic"
    # Comparisons send pieces of other topics to the card maker, so the notes are never just the new ones.
    all_topics = "This can include notes of all your topics."
    if makes_cards and checks_answers:
        return f"Your notes and the answers you type are sent to Anthropic. {all_topics}"
    if makes_cards:
        return (
            f"Your notes are sent to Anthropic to make the cards. {all_topics} "
            "The answers you type stay at home."
        )
    if checks_answers:
        # A debate is about the whole section the card was made from, not only about its quote.
        return (
            "The answers you type are sent to Anthropic, each with its card and the piece of your notes it "
            "was made from, up to about a page. The rest of your notes stays at home."
        )
    return ""
