"""What the panel on top of the topic page shows: the notes that cards are being made from, and what came of
those that are done.
"""

from dataclasses import dataclass
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from quiz.library import NotesInProgress, active_card_counts_by_source, left_out_counts_by_source
from quiz.models import NoteSource, Topic
from quiz.web.helpers import fingerprint, quiz_button_context

# Not shown by this panel: why the buttons of the two other panels are grey meanwhile.
CARDS_BEING_MADE_MESSAGE = "Cards are being made from your notes. You can use this when they are done."


@dataclass
class FinishedNotes:
    """Notes that cards are no longer being made from, for the panel to say what came of them."""

    source: NoteSource
    card_count: int
    left_out_count: int

    @property
    def made_count(self) -> int:
        """All cards that were made and not removed, also those that are not in the quiz."""
        return self.card_count + self.left_out_count


def progress_url(topic_id: int, in_progress: list[NotesInProgress], finished_ids: set[int]) -> str:
    """Where the panel asks for its next update. See making_progress()."""
    query = {
        "making_ids": [notes.source_id for notes in in_progress],
        "finished_ids": sorted(finished_ids),
        "shown": fingerprint(in_progress),
    }
    return f"/topics/{topic_id}/progress?{urlencode(query, doseq=True)}"


def making_context(
    db: Session, topic: Topic, in_progress: list[NotesInProgress], finished_ids: set[int]
) -> dict:
    """What the panel on top of the topic page needs: the notes in progress, and what came of those done."""
    finished = finished_notes(db, topic, finished_ids)
    context = {
        "in_progress": in_progress,
        "finished_notes": finished,
        "new_card_count": sum(notes.card_count for notes in finished),
        "left_out_count": sum(notes.left_out_count for notes in finished),
        "progress_url": progress_url(topic.id, in_progress, finished_ids),
    }
    # Only what came of the notes, shown when none are in progress, has the button to the quiz.
    if finished and not in_progress:
        context |= quiz_button_context(db)
    return context


def finished_notes(db: Session, topic: Topic, finished_ids: set[int]) -> list[FinishedNotes]:
    """Those of the topic's notes that are in `finished_ids`, oldest first. Deleted ones are left out."""
    if not finished_ids:
        return []
    card_counts = active_card_counts_by_source(db, topic.id)
    left_out_counts = left_out_counts_by_source(db, topic.id)
    return [
        FinishedNotes(
            source=source,
            card_count=card_counts.get(source.id, 0),
            left_out_count=left_out_counts.get(source.id, 0),
        )
        for source in topic.notes
        if source.id in finished_ids
    ]
