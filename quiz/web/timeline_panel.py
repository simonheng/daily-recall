"""What the panel "Timeline" on the topic page shows: the button while notes are unread, years are to be
looked up or questions are missing, that the button's work goes on, how many questions that gave and where
they are, and the people, events and empires found so far.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from quiz.categories import has_timeline
from quiz.config import Settings
from quiz.generation import timeline_job
from quiz.generation.timeline_questions import new_timeline_cards
from quiz.library import UNFINISHED_STATUSES
from quiz.models import TimelineEntry, TimelineStatus, Topic
from quiz.preferences import Preferences, load_preferences
from quiz.question_types.kinds import Kind
from quiz.timeline.database import (
    count_timeline_cards,
    has_active_timeline_cards,
    other_timeline_topics,
    timeline_entries_of_topic,
)
from quiz.timeline.entries import merged_entries
from quiz.web.making_panel import CARDS_BEING_MADE_MESSAGE

PLACE_IN_TIME_OFF_MESSAGE = 'Switch on "Place in time" in Settings to make timeline questions.'


@dataclass(frozen=True, kw_only=True)
class TimelinePanel:
    """While the button's work goes on, only `is_busy`, `entries` and `card_count` are filled in."""

    is_busy: bool  # Notes are being read, years looked up or questions saved.
    why_grey: str = ""  # "" when the button works.
    error: str = ""
    years_error: str = ""
    notes_count: int = 0
    unread_count: int = 0
    # People and periods whose years the button can look up.
    missing_years_count: int = 0
    # The card maker can search the internet, and AI-chosen questions are on.
    search_is_on: bool = False
    entries: list[TimelineEntry]  # In order of time, those without a year last.
    new_count: int | None = None  # Of questions, only right after the button's work.
    card_count: int  # Goes along with an update, to know later how many are new.
    has_questions: bool = False  # In the section "Timeline questions".
    # Questions that the timeline has and no card asks, with all notes read, such as after deleting the notes
    # that a question belonged to.
    has_unmade_questions: bool = False
    # The topic has something on its timeline or questions from it, and no other topic has anything on one.
    waits_for_second_timeline: bool = False

    @property
    def has_work(self) -> bool:
        """Whether there is something for the button to do."""
        return self.unread_count > 0 or self.missing_years_count > 0 or self.has_unmade_questions

    @property
    def can_start(self) -> bool:
        return self.has_work and not self.is_busy and not self.why_grey

    @property
    def tap_may_cost_a_search(self) -> bool:
        """Unread notes can turn out to lack years too."""
        return self.search_is_on and (self.unread_count > 0 or self.missing_years_count > 0)

    @property
    def making_questions_failed(self) -> bool:
        """The button's work is just over and made no question, though the timeline has some to make. A tap
        that leaves some for the next one has made others, so only a failure ends like this.
        """
        return self.new_count == 0 and self.has_unmade_questions

    @property
    def gave_no_questions(self) -> bool:
        """All notes are read and all years looked up, and what was found made no question."""
        return bool(self.entries) and not self.card_count and not self.has_work


def timeline_panel(
    settings: Settings, db: Session, topic: Topic, cards_before: int | None = None
) -> TimelinePanel | None:
    """None for a topic without a timeline, which has no panel. `cards_before` is how many timeline questions
    there were when the page began to wait for the button's work.
    """
    if not has_timeline(topic):
        return None
    # The statuses are read before the entries. The reading saves both at once, so while these still say that
    # it runs, the page asks again.
    unread = [notes for notes in topic.notes if notes.timeline_status != TimelineStatus.READ]
    # Also while the thread looks up years or saves the questions. Asked before counting them, so that a
    # count after its end has them all.
    is_busy = any(
        notes.timeline_status == TimelineStatus.READING for notes in unread
    ) or timeline_job.is_running(topic.id)
    # Counted right after that, because a card saved in between is in this count, so the page would never
    # call it new.
    card_count = count_timeline_cards(db, topic.id)
    entries = merged_entries(timeline_entries_of_topic(topic))
    if is_busy:
        return TimelinePanel(is_busy=True, entries=entries, card_count=card_count)
    new_count = None
    if cards_before is not None:
        # Not below 0, also when notes were deleted meanwhile, with their questions.
        new_count = max(card_count - cards_before, 0)
    can_search = settings.can_search_the_web()
    preferences = load_preferences(db)
    has_questions = has_active_timeline_cards(db, topic.id)
    return TimelinePanel(
        is_busy=False,
        why_grey=why_grey(preferences, topic),
        error=next((notes.timeline_error for notes in unread if notes.timeline_error), ""),
        years_error=topic.years_error,
        notes_count=len(topic.notes),
        unread_count=len(unread),
        missing_years_count=len(timeline_job.years_to_look_up(db, topic, can_search)),
        search_is_on=can_search and preferences.ai_chosen_on,
        entries=entries,
        new_count=new_count,
        card_count=card_count,
        has_questions=has_questions,
        # With unread notes the button is there anyway, and reading them makes every missing question.
        has_unmade_questions=not unread and bool(new_timeline_cards(db, topic)),
        waits_for_second_timeline=bool(entries or has_questions)
        and not any(timeline_entries_of_topic(other) for other in other_timeline_topics(db, topic)),
    )


def why_grey(preferences: Preferences, topic: Topic) -> str:
    """Why the button does not work, or "" when it does. The first reason that is true counts."""
    # The questions would be made, and reading for them paid, and then never asked.
    if Kind.TIMELINE_ORDER in preferences.switched_off_kinds:
        return PLACE_IN_TIME_OFF_MESSAGE
    if any(notes.status in UNFINISHED_STATUSES for notes in topic.notes):
        return CARDS_BEING_MADE_MESSAGE
    return ""
