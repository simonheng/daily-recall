"""Today's quiz: starting it, its current card, answering and moving on. All devices share it.

Like quiz.sessions, these functions add and change rows but do not commit; the caller owns the transaction
(see quiz.db.session_scope). So a review and the progress of the quiz are saved together.
"""

from datetime import date, datetime

from sqlalchemy.orm import Session

from quiz.models import Card, DailyQuiz
from quiz.preferences import load_preferences
from quiz.quiz_days import quiz_day_of
from quiz.sessions import build_daily_session, mark_session_finished, record_review


def todays_quiz(db: Session, today: date) -> DailyQuiz | None:
    """The quiz of the quiz day `today`, finished or not. None if none was started."""
    return db.get(DailyQuiz, today)


def start_quiz(db: Session, now: datetime) -> DailyQuiz | None:
    """The quiz in progress, or else a new one: today's first, or an extra round. None when there are no cards
    to ask.

    Raises IntegrityError when another device saved today's first quiz at the same moment.
    """
    today = quiz_day_of(now)
    quiz = todays_quiz(db, today)
    if quiz is not None and not quiz.is_finished:
        return quiz

    card_ids = choose_card_ids(db, now)
    if not card_ids:
        return None
    if quiz is None:
        quiz = DailyQuiz(day=today)
        db.add(quiz)
    quiz.card_ids = card_ids
    quiz.cards_done = 0
    db.flush()
    return quiz


def choose_card_ids(db: Session, now: datetime) -> list[int]:
    """The cards of a quiz started now, following the settings page."""
    preferences = load_preferences(db)
    return build_daily_session(
        db,
        now,
        size=preferences.questions_per_day,
        switched_off_kinds=preferences.switched_off_kinds,
        ai_chosen_on=preferences.ai_chosen_on,
    )


def current_card(db: Session, quiz: DailyQuiz) -> Card | None:
    """The card to ask now, or None when the quiz is done.

    Moves the quiz past cards that were removed, set aside or deleted since it started.
    """
    while not quiz.is_finished:
        card = db.get(Card, quiz.current_card_id)
        if card is not None and card.is_active:
            return card
        go_to_next_card(db, quiz)
    return None


def is_being_asked(db: Session, card_id: int, today: date) -> bool:
    """Is this the current card of today's quiz? Unlike current_card, it does not move the quiz on."""
    quiz = todays_quiz(db, today)
    return quiz is not None and not quiz.is_finished and quiz.current_card_id == card_id


def answer_current_card(
    db: Session, quiz: DailyQuiz, rating: int, answer_text: str, now: datetime, feedback: str = ""
) -> None:
    """Save the review of the current card and move on."""
    record_review(db, quiz.current_card_id, rating, answer_text, now, feedback)
    go_to_next_card(db, quiz)


def go_to_next_card(db: Session, quiz: DailyQuiz) -> None:
    """Leave the current card behind. After the last card, the quiz day counts toward the streak."""
    quiz.cards_done += 1
    if quiz.is_finished:
        mark_session_finished(db, quiz.day)
