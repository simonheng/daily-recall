"""What the user can change on the settings page: how many questions a day, and which types.

Kept in the database, so all devices use the same settings. How to reach the LLM is not here but in
.env (see quiz/config.py), because that includes a secret key.
"""

from sqlalchemy.orm import Session

from quiz.models import Preferences

DEFAULT_QUESTIONS_PER_DAY = 10
MIN_QUESTIONS_PER_DAY = 1
MAX_QUESTIONS_PER_DAY = 50

ONLY_ROW_ID = 1


class PreferencesError(Exception):
    """The settings can't be saved like this. The message is shown to the user."""


def load_preferences(db: Session) -> Preferences:
    """The saved settings, or the standard ones when nothing was saved yet."""
    saved_preferences = db.get(Preferences, ONLY_ROW_ID)
    if saved_preferences is not None:
        return saved_preferences
    return Preferences(questions_per_day=DEFAULT_QUESTIONS_PER_DAY, switched_off_kinds=[])


def save_preferences(
    db: Session, questions_per_day: str, chosen_kinds: list[str], all_kinds: list[str]
) -> None:
    """Check and save what was filled in. Raises PreferencesError when something is not right."""
    question_count = read_questions_per_day(questions_per_day)
    switched_off_kinds = [kind for kind in all_kinds if kind not in chosen_kinds]
    if switched_off_kinds == all_kinds:
        raise PreferencesError("Choose at least one question type.")

    preferences = Preferences(
        id=ONLY_ROW_ID, questions_per_day=question_count, switched_off_kinds=switched_off_kinds
    )
    # Replaces the row when there is one already.
    db.merge(preferences)
    db.flush()


def read_questions_per_day(text: str) -> int:
    message = f"Questions per day must be a number from {MIN_QUESTIONS_PER_DAY} to {MAX_QUESTIONS_PER_DAY}."
    try:
        question_count = int(text)
    except ValueError:
        raise PreferencesError(message) from None
    if not MIN_QUESTIONS_PER_DAY <= question_count <= MAX_QUESTIONS_PER_DAY:
        raise PreferencesError(message)
    return question_count
