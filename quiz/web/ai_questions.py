"""What the panel "AI-chosen questions" on the topic page shows: the button, why it is grey, or how the search
is going.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from quiz.config import Settings
from quiz.library import UNFINISHED_STATUSES, ai_chosen_source, count_ai_chosen_cards, known_questions
from quiz.models import SourceStatus, Topic
from quiz.preferences import load_preferences
from quiz.question_types.kinds import Kind

# The card makers that can't search the internet, as the reason names them.
NAMES_WITHOUT_SEARCH = {"ollama": "Ollama", "openai": "OpenAI"}

ONLY_CLAUDE_MESSAGE = "This only works when Claude makes your cards. Yours are made with {name}."
SWITCHED_OFF_MESSAGE = "AI-chosen questions are switched off in Settings."
MULTIPLE_CHOICE_OFF_MESSAGE = (
    "AI-chosen questions are multiple choice, and those are switched off in Settings."
)
CARDS_BEING_MADE_MESSAGE = "Cards are being made from your notes. You can use this when they are done."
NO_QUESTIONS_MESSAGE = "Add notes first. Your questions show what to look for."
NOTHING_LEFT_MESSAGE = (
    "No more questions were found that are good enough. Add notes to this topic to try again."
)


@dataclass(frozen=True)
class AiQuestionsPanel:
    is_busy: bool  # The internet is being searched.
    why_grey: str  # "" when the button works.
    error: str
    new_count: int | None  # Only right after a search.
    card_count: int  # Goes along with an update, to know later how many are new.

    @property
    def can_start(self) -> bool:
        """Whether a tap starts a search now."""
        return not self.is_busy and not self.why_grey


def ai_questions_panel(
    settings: Settings, db: Session, topic: Topic, cards_before: int | None = None
) -> AiQuestionsPanel:
    """`cards_before` is how many AI-chosen cards there were when the page began to wait for the search."""
    card_count = count_ai_chosen_cards(db, topic.id)
    source = ai_chosen_source(topic)
    if source is not None:
        # Read after counting. The search saves its cards and its status at once, so while this still says
        # that it runs, the count is from before the new cards.
        db.refresh(source)
        if source.status in UNFINISHED_STATUSES:
            return AiQuestionsPanel(
                is_busy=True, why_grey="", error="", new_count=None, card_count=card_count
            )

    reason = why_grey(settings, db, topic)
    error = source.error if source is not None and source.status == SourceStatus.FAILED else ""
    new_count = None
    # When nothing is left, the reason says it.
    if cards_before is not None and not error and reason != NOTHING_LEFT_MESSAGE:
        # Counted again: the search can have ended just after the count above.
        new_count = count_ai_chosen_cards(db, topic.id) - cards_before
    return AiQuestionsPanel(
        is_busy=False, why_grey=reason, error=error, new_count=new_count, card_count=card_count
    )


def why_grey(settings: Settings, db: Session, topic: Topic) -> str:
    """Why the button does not work, or "" when it does. The first reason that is true counts."""
    if not settings.can_search_the_web():
        name = NAMES_WITHOUT_SEARCH[settings.card_maker().provider]
        return ONLY_CLAUDE_MESSAGE.format(name=name)
    preferences = load_preferences(db)
    if not preferences.ai_chosen_on:
        return SWITCHED_OFF_MESSAGE
    # They would be paid for and then never asked.
    if Kind.MULTIPLE_CHOICE in preferences.switched_off_kinds:
        return MULTIPLE_CHOICE_OFF_MESSAGE
    # The request needs the questions of these notes, to leave them out.
    if any(notes.status in UNFINISHED_STATUSES for notes in topic.notes):
        return CARDS_BEING_MADE_MESSAGE
    if not known_questions(db, topic.id):
        return NO_QUESTIONS_MESSAGE
    source = ai_chosen_source(topic)
    if source is not None and source.nothing_left:
        return NOTHING_LEFT_MESSAGE
    return ""
