"""What several tests of the timeline set up in the database."""

from sqlalchemy.orm import Session

from quiz.models import NoteSource, TimelineEntry, Topic
from quiz.preferences import save_preferences
from quiz.question_types.kinds import Kind
from tests.factories import make_source


def add_notes(db: Session, topic: Topic, *entries: TimelineEntry) -> NoteSource:
    """Notes whose timeline has these entries."""
    source = make_source(db, topic)
    source.timeline_entries = list(entries)
    db.commit()
    db.refresh(topic)
    return source


def switch_ai_chosen_questions_off(db: Session) -> None:
    save_preferences(db, "10", list(Kind), list(Kind), "violet", False)
    db.commit()
