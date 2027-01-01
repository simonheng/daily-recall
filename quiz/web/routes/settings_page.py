"""The settings page: how many questions a day, which question types, the AI-chosen cards and which colours.
It also offers the backup, whose routes are in backup.py.
"""

from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from quiz.config import Settings
from quiz.copies import CopyReason, saved_copies
from quiz.models import ModelRole, TokenCount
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
from quiz.token_counts import load_token_counts
from quiz.web.helpers import app_settings, date_and_time, date_in_words, open_db, templates

router = APIRouter()

# The providers that get what is sent to them out of the home.
COMPANIES = {"anthropic": "Anthropic", "openai": "OpenAI"}
COPY_REASONS_IN_WORDS = {CopyReason.UPDATE: "before an update", CopyReason.RESTORE: "before a restore"}
# In the order of their lines on the page.
JOBS_IN_WORDS = {ModelRole.CARD_MAKER: "make cards", ModelRole.ANSWER_CHECKER: "check answers"}


@router.get("/settings")
def settings_page(request: Request, saved: bool = False, restored: str = "") -> Response:
    """`restored` is "true" after a restore, and "again" when that was asked for a second time."""
    with open_db(request) as db:
        preferences = load_preferences(db)
        chosen_kinds = [kind for kind in Kind if kind not in preferences.switched_off_kinds]
        return render_settings_page(
            request,
            db,
            preferences.questions_per_day,
            chosen_kinds,
            preferences.ai_chosen_on,
            load_color_scheme(db),
            is_saved=saved,
            restored=restored,
        )


@router.post("/settings")
def save_settings(
    request: Request,
    questions_per_day: Annotated[str, Form()] = "",
    kinds: Annotated[list[str] | None, Form()] = None,
    color_scheme: Annotated[str, Form()] = "",
    ai_chosen: Annotated[bool, Form()] = False,
) -> Response:
    """`kinds` are the ticked types and `ai_chosen` is the switch for AI-chosen cards. A browser leaves out
    what is not ticked.
    """
    chosen_kinds = kinds or []
    with open_db(request) as db:
        try:
            save_preferences(db, questions_per_day, chosen_kinds, list(Kind), color_scheme, ai_chosen)
        except PreferencesError as error:
            # Without a known choice the saved one is ticked, so that pressing Save again works.
            chosen_scheme = color_scheme if color_scheme in COLOR_SCHEMES else load_color_scheme(db)
            return render_settings_page(
                request, db, questions_per_day, chosen_kinds, ai_chosen, chosen_scheme, error=str(error)
            )
    return RedirectResponse("/settings?saved=true", status_code=303)


def render_settings_page(
    request: Request,
    db: Session,
    questions_per_day: int | str,
    chosen_kinds: list[str],
    ai_chosen_on: bool,
    chosen_color_scheme: str,
    is_saved: bool = False,
    restored: str = "",
    error: str = "",
) -> Response:
    context = {
        "questions_per_day": questions_per_day,
        "min_questions": MIN_QUESTIONS_PER_DAY,
        "max_questions": MAX_QUESTIONS_PER_DAY,
        "chosen_kinds": chosen_kinds,
        "ai_chosen_on": ai_chosen_on,
        "chosen_color_scheme": chosen_color_scheme,
        "llm_lines": describe_llm(app_settings(request)),
        "privacy_note": what_leaves_the_home(app_settings(request)),
        "token_lines": describe_tokens(load_token_counts(db), date.today()),
        "is_saved": is_saved,
        "restored": restored,
        "earlier_copies": describe_copies(request.app.state.database_file),
        "error": error,
    }
    return templates.TemplateResponse(request, "settings.html", context, status_code=400 if error else 200)


def describe_copies(database_file: Path | None) -> list[dict[str, str]]:
    """The copies the app made, newest first. A database in memory has none."""
    if database_file is None:
        return []
    return [
        {
            "name": copy.file.name,
            "made_at": date_and_time(copy.made_at, date.today()),
            "reason": COPY_REASONS_IN_WORDS[copy.reason],
        }
        for copy in saved_copies(database_file)
    ]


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


def describe_tokens(counts: dict[str, TokenCount], today: date) -> list[str]:
    """One line for each job, also for one without a count. `counts` are by role."""
    return [
        f"Tokens used to {job}: {_count_in_words(counts.get(role), today)}."
        for role, job in JOBS_IN_WORDS.items()
    ]


def _count_in_words(count: TokenCount | None, today: date) -> str:
    if count is None:
        return "none counted yet"
    since = date_in_words(count.since, today)
    return f"{count.tokens_read:,} read and {count.tokens_written:,} written since {since}"


def what_leaves_the_home(settings: Settings) -> str:
    """What is sent to a company outside, or "" when no company has a role."""
    cards_company = COMPANIES.get(settings.card_maker().provider)
    answers_company = COMPANIES.get(settings.answer_checker().provider)
    # Comparisons send pieces of other topics to the card maker, so the notes are never just the new ones.
    # Reading notes for a timeline sends them to the card maker again.
    more_about_notes = (
        'This can include notes of all your topics. When you tap "Make timeline questions", the notes of '
        "that topic that were not read for the timeline yet are sent once more."
    )
    # Only Claude can search the internet, for missing years and for AI-chosen questions.
    if settings.card_maker().provider == "anthropic":
        more_about_notes += (
            " Then the title of the topic and the names of people and periods without a year, with their "
            "kind and group, are sent to Anthropic, which searches the internet for the years."
            ' When you tap "Generate 5 questions", the title and the questions of that topic are sent to '
            "Anthropic too, which searches the internet with them."
        )
    if cards_company and cards_company == answers_company:
        return f"Your notes and the answers you type are sent to {cards_company}. {more_about_notes}"

    notes_sent = f"Your notes are sent to {cards_company} to make the cards. {more_about_notes}"
    # A debate is about the whole section the card was made from, not only about its quote.
    answers_sent = (
        f"The answers you type are sent to {answers_company}, each with its card and the piece of your notes "
        "it was made from, up to about a page. Some new cards are sent too, each with its quote, to check "
        "that the question is fair."
    )
    if cards_company and answers_company:
        return f"{notes_sent} {answers_sent}"
    if cards_company:
        return f"{notes_sent} The answers you type stay at home."
    if answers_company:
        return f"{answers_sent} The rest of your notes stays at home."
    return ""
