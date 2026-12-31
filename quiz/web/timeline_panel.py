"""What the panel "Timeline" on the topic page shows: the button while notes are unread, or that they are
being read, and the people, events and empires found so far.
"""

from dataclasses import dataclass

from quiz.categories import has_timeline
from quiz.library import UNFINISHED_STATUSES, timeline_entries_of_topic
from quiz.models import TimelineEntry, TimelineStatus, Topic
from quiz.timeline import merged_entries
from quiz.web.ai_questions import CARDS_BEING_MADE_MESSAGE


@dataclass(frozen=True)
class TimelinePanel:
    is_reading: bool
    why_grey: str  # "" when the button works.
    error: str
    notes_count: int
    unread_count: int
    entries: list[TimelineEntry]  # In order of time, those without a year last.

    @property
    def can_start(self) -> bool:
        return self.unread_count > 0 and not self.is_reading and not self.why_grey


def timeline_panel(topic: Topic) -> TimelinePanel | None:
    """None for a topic without a timeline, which has no panel."""
    if not has_timeline(topic):
        return None
    # The statuses are read before the entries. The reading saves both at once, so while these still say that
    # it runs, the page asks again.
    unread = [notes for notes in topic.notes if notes.timeline_status != TimelineStatus.READ]
    is_reading = any(notes.timeline_status == TimelineStatus.READING for notes in unread)
    being_made = any(notes.status in UNFINISHED_STATUSES for notes in topic.notes)
    return TimelinePanel(
        is_reading=is_reading,
        why_grey=CARDS_BEING_MADE_MESSAGE if being_made else "",
        error=next((notes.timeline_error for notes in unread if notes.timeline_error), ""),
        notes_count=len(topic.notes),
        unread_count=len(unread),
        entries=merged_entries(timeline_entries_of_topic(topic)),
    )
