"""What the panel "Timeline" on the topic page shows: the button while notes are unread or questions are
missing, that notes are being read, how many questions that gave and where they are, and the people, events
and empires found so far.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from quiz.categories import has_timeline
from quiz.generation import timeline_job
from quiz.generation.timeline import new_timeline_cards
from quiz.library import (
    UNFINISHED_STATUSES,
    count_timeline_cards,
    has_active_timeline_cards,
    timeline_entries_of_topic,
)
from quiz.models import TimelineEntry, TimelineStatus, Topic
from quiz.timeline import FEWEST_IN_A_QUESTION, merged_entries
from quiz.web.ai_questions import CARDS_BEING_MADE_MESSAGE


@dataclass(frozen=True)
class TimelinePanel:
    is_reading: bool
    why_grey: str  # "" when the button works.
    error: str
    notes_count: int
    unread_count: int
    entries: list[TimelineEntry]  # In order of time, those without a year last.
    new_count: int | None  # Of questions, only right after the button's work.
    card_count: int  # Goes along with an update, to know later how many are new.
    has_questions: bool  # In the section "Timeline questions".
    # Questions that the timeline has and no card asks, with all notes read, such as after deleting the notes
    # that a question belonged to.
    has_unmade_questions: bool

    @property
    def can_start(self) -> bool:
        has_work = self.unread_count > 0 or self.has_unmade_questions
        return has_work and not self.is_reading and not self.why_grey

    @property
    def lacks_years_for_a_question(self) -> bool:
        """All notes are read, and what was found has too few years for any question."""
        if not self.entries or self.unread_count or self.has_questions:
            return False
        return sum(entry.start_year is not None for entry in self.entries) < FEWEST_IN_A_QUESTION


def timeline_panel(db: Session, topic: Topic, cards_before: int | None = None) -> TimelinePanel | None:
    """None for a topic without a timeline, which has no panel. `cards_before` is how many timeline questions
    there were when the page began to wait for the button's work.
    """
    if not has_timeline(topic):
        return None
    # The statuses are read before the entries. The reading saves both at once, so while these still say that
    # it runs, the page asks again.
    unread = [notes for notes in topic.notes if notes.timeline_status != TimelineStatus.READ]
    # Also while the thread still saves the questions. Asked before counting them, so that a count after
    # its end has them all.
    is_reading = any(
        notes.timeline_status == TimelineStatus.READING for notes in unread
    ) or timeline_job.is_running(topic.id)
    card_count = count_timeline_cards(db, topic.id)
    new_count = None
    if cards_before is not None and not is_reading:
        # Not below 0, also when notes were deleted meanwhile, with their questions.
        new_count = max(card_count - cards_before, 0)
    being_made = any(notes.status in UNFINISHED_STATUSES for notes in topic.notes)
    return TimelinePanel(
        is_reading=is_reading,
        why_grey=CARDS_BEING_MADE_MESSAGE if being_made else "",
        error=next((notes.timeline_error for notes in unread if notes.timeline_error), ""),
        notes_count=len(topic.notes),
        unread_count=len(unread),
        entries=merged_entries(timeline_entries_of_topic(topic)),
        new_count=new_count,
        card_count=card_count,
        has_questions=has_active_timeline_cards(db, topic.id),
        # With unread notes the button is there anyway, and reading them makes every missing question.
        has_unmade_questions=not unread and bool(new_timeline_cards(db, topic)),
    )
