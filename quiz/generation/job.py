"""Generate cards for a NoteSource in a background thread, so a slow local model never blocks a page.

For each section of the notes: the normal cards (multiple choice and free text), then one card of a special
type. After the last section: up to two comparisons with other topics (comparisons.py chooses the sections).

When all normal cards of a section are saved, one more request asks which of them are about small details,
and those are set aside: they are in no quiz unless the user puts them back. When that request fails, all of
them stay, without a message on the page.

Then the free-text cards that stay are checked for a question that another answer fits too
(quiz/llm/fairness.py). Such a card is rewritten or set aside. This is the only step that asks the answer
checker; all other requests go to the card maker. A failed request ends this check for the section, again
without a message.

Progress is written to the NoteSource row after every section (sections_done / sections_total), and the topic
page and the home page ask for it while cards are being made. All sections done but still generating means
that comparisons are being made. Cards are saved as soon as they are ready, so a failing request never loses
the cards saved before it. A free-text card is ready only after the check of its answer, a puzzle or a view
to defend only after its check. A card that such a check refuses drops only that card. When the request for
it fails (the model gives no answer), that card is lost, and for a free-text card also the section's free-text
cards whose answer is still to be checked. The later check for another right answer loses nothing.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from quiz.cards.checks import GeneratedCard
from quiz.categories import has_timeline
from quiz.daily_quiz import is_being_asked
from quiz.db import session_scope
from quiz.generation.comparisons import OtherSection, find_sections_to_compare, most_related_sections
from quiz.generation.timeline import new_timeline_cards
from quiz.library import (
    UNFINISHED_STATUSES,
    SourceKey,
    allow_ai_questions_again,
    find_source,
    is_untouched,
    set_card_aside,
)
from quiz.llm.base import LLMError, LLMProvider
from quiz.llm.card_requests import generate_cards, generate_comparison, generate_special_card
from quiz.llm.fairness import QuestionCheck, check_question, find_other_answers
from quiz.llm.importance import find_minor_cards
from quiz.models import Card, NoteSource, SourceStatus, TimelineStatus, Topic, utc_now
from quiz.notes.chunking import split_into_sections
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import SPECIAL_KINDS
from quiz.quiz_days import quiz_day_of
from quiz.scheduler import new_card_schedule

logger = logging.getLogger(__name__)

SessionFactory = sessionmaker[Session]
# Returns the card maker or the answer checker.
ProviderFactory = Callable[[], LLMProvider]

INTERRUPTED_MESSAGE = "Making cards was interrupted. Press Regenerate cards."
# For a search for AI-chosen questions (quiz/generation/ai_chosen_job.py). The page says before it that no
# questions were added.
AI_QUESTIONS_INTERRUPTED_MESSAGE = "The app was stopped before they were ready."
# For reading notes for a timeline (quiz/generation/timeline_job.py).
TIMELINE_INTERRUPTED_MESSAGE = "The app was stopped while reading them."
NO_CARDS_MESSAGE = "No cards could be made from these notes."

# How the threads that make cards are told apart from others.
THREAD_NAME_PREFIX = "generate-cards-"
# Comparisons are long questions of which one a day is asked, so a few per upload are plenty.
MAX_COMPARISONS = 2

# Held from looking at what cards ask until the new timeline questions are saved. One lock for all topics, as
# a question can be about two of them.
_timeline_cards_lock = threading.Lock()


def start_generation(
    session_factory: SessionFactory,
    make_card_maker: ProviderFactory,
    make_answer_checker: ProviderFactory,
    source_id: int,
) -> threading.Thread:
    """Run card generation for one note source in a background thread and return that thread."""
    args = (session_factory, make_card_maker, make_answer_checker, source_id)
    return start_thread(run_generation, args, key=source_id)


def start_thread(run: Callable[..., None], args: tuple, key: object) -> threading.Thread:
    """Run `run(*args)` in a background thread and return that thread. `key` tells these threads apart. Their
    names tell that they work on notes, see cards_are_being_made().
    """
    thread = threading.Thread(target=run, args=args, name=f"{THREAD_NAME_PREFIX}{key}", daemon=True)
    thread.start()
    return thread


def cards_are_being_made() -> bool:
    """Whether a thread is making cards now, also for notes that were deleted meanwhile, or searching for
    AI-chosen questions, or reading notes for a timeline.
    """
    return any(thread.name.startswith(THREAD_NAME_PREFIX) for thread in threading.enumerate())


def thread_is_running(key: object) -> bool:
    """Whether the thread that start_thread() started with this key is still at work."""
    name = f"{THREAD_NAME_PREFIX}{key}"
    return any(thread.name == name for thread in threading.enumerate())


def run_generation(
    session_factory: SessionFactory,
    make_card_maker: ProviderFactory,
    make_answer_checker: ProviderFactory,
    source_id: int,
) -> None:
    """Ask the LLM for cards for every section of the notes, then for comparisons with other topics.

    Unexpected errors are shown on the topic page, because in a background thread they would vanish.
    """
    source_key = find_source_key(session_factory, source_id)
    if source_key is None:
        return

    try:
        job = start_job(session_factory, make_card_maker(), make_answer_checker(), source_key)
        for section_index in range(len(job.sections)):
            make_section_cards(job, section_index)
        make_comparisons(job)
        finish_job(job)
    except NotesDeletedError:
        logger.info("Note source %s was deleted, so its card generation stopped", source_id)
    except Exception as error:
        logger.exception("Card generation for note source %s crashed", source_id)
        mark_failed(session_factory, source_key, f"Something went wrong: {error}")


@dataclass
class GenerationJob:
    """What the steps of one run share."""

    session_factory: SessionFactory
    card_maker: LLMProvider
    answer_checker: LLMProvider
    source_key: SourceKey
    topic_id: int
    topic_title: str
    sections: list[str]
    cards_saved: int = 0
    # The last LLM problem. The job goes on after one, so it can end with cards as well as an error.
    last_error: str = ""


class NotesDeletedError(Exception):
    """The user deleted the notes while cards were being made from them."""


def start_job(
    session_factory: SessionFactory,
    card_maker: LLMProvider,
    answer_checker: LLMProvider,
    source_key: SourceKey,
) -> GenerationJob:
    """Split the notes into sections and mark the source as generating."""
    with session_scope(session_factory) as db:
        source = get_source(db, source_key)
        sections = split_into_sections(source.text)
        source.status = SourceStatus.GENERATING
        source.sections_total = len(sections)
        source.sections_done = 0
        source.error = ""
        return GenerationJob(
            session_factory=session_factory,
            card_maker=card_maker,
            answer_checker=answer_checker,
            source_key=source_key,
            topic_id=source.topic_id,
            topic_title=source.topic.title,
            sections=sections,
        )


def finish_job(job: GenerationJob) -> None:
    """Done when at least one card was made (an LLM error stays visible); failed otherwise."""
    with session_scope(job.session_factory) as db:
        source = get_source(db, job.source_key)
        if job.cards_saved > 0:
            source.status = SourceStatus.DONE
            source.error = job.last_error
        else:
            source.status = SourceStatus.FAILED
            source.error = job.last_error or NO_CARDS_MESSAGE


# --- Cards from one section -----------------------------------------------------------------------


def make_section_cards(job: GenerationJob, section_index: int) -> None:
    """The normal cards and one special card. The normal ones are saved first, so a later failure can't lose
    them. A free-text card is saved only after the check of its answer, a puzzle or a view after its check."""
    section = job.sections[section_index]
    previous_section = job.sections[section_index - 1] if section_index > 0 else ""
    # Starting at the source's id gives short notes, which have only one section, different kinds too.
    special_kind = SPECIAL_KINDS[(job.source_key.id + section_index) % len(SPECIAL_KINDS)]

    make_normal_cards(job, section, previous_section)

    try:
        special_card = generate_special_card(job.card_maker, special_kind, job.topic_title, section)
        if special_card is not None:
            save_cards(job, [special_card])
    except LLMError as error:
        remember_error(job, error)

    with session_scope(job.session_factory) as db:
        get_source(db, job.source_key).sections_done += 1


def make_normal_cards(job: GenerationJob, section: str, previous_section: str) -> None:
    """The multiple-choice and free-text cards of a section. Once all are saved, the small details among them
    are set aside, and the other free-text cards are checked.
    """
    cards: list[GeneratedCard] = []
    card_ids: list[int] = []
    try:
        # Saving also stops the job when the notes were deleted meanwhile, so no more is asked then.
        for ready_cards in generate_cards(job.card_maker, job.topic_title, section, previous_section):
            card_ids += save_cards(job, ready_cards)
            cards += ready_cards
    except LLMError as error:
        remember_error(job, error)
        return

    if not cards:
        return
    minor_positions = set_minor_cards_aside(job, cards, card_ids)
    typed_cards = {
        card_id: card
        for position, (card_id, card) in enumerate(zip(card_ids, cards, strict=True))
        if card.kind == Kind.FREE_TEXT and position not in minor_positions
    }
    check_typed_questions(job, section, typed_cards)


def set_minor_cards_aside(job: GenerationJob, cards: list[GeneratedCard], card_ids: list[int]) -> set[int]:
    """Set the small details aside and return their positions in `cards`, which were saved under `card_ids`.

    When in doubt, a card stays in the quiz.
    """
    try:
        minor_cards = find_minor_cards(job.card_maker, job.topic_title, cards)
    except LLMError as error:
        # Not remembered for the page: it would say that some cards could not be made, and all were.
        logger.warning(
            "All cards of a section of note source %s stay, as rating them failed: %s",
            job.source_key.id,
            error,
        )
        return set()

    with session_scope(job.session_factory) as db:
        get_source(db, job.source_key)
        for position, reason in minor_cards.items():
            set_card_aside(db, db.get(Card, card_ids[position]))
            logger.info("A card about a small detail (%s): %r", reason, cards[position].question)
    return set(minor_cards)


def check_typed_questions(job: GenerationJob, section: str, typed_cards: dict[int, GeneratedCard]) -> None:
    """Rewrite or set aside the cards, given by their ids, to whose question another answer is right too.

    When in doubt, a card stays as it is.
    """
    if not typed_cards:
        return
    card_ids, cards = list(typed_cards), list(typed_cards.values())
    try:
        other_answers = find_other_answers(job.card_maker, job.topic_title, cards)
        for position, other_answer in other_answers.items():
            check = check_question(
                job.card_maker,
                job.answer_checker,
                job.topic_title,
                section,
                cards[position],
                other_answer,
            )
            save_question_check(job, card_ids[position], cards[position], check)
    except LLMError as error:
        # One failure ends the check of the section, as a model that hangs would cost minutes per card. Not
        # remembered for the page, as with the rating.
        logger.warning(
            "Not all typed cards of a section of note source %s were checked: %s", job.source_key.id, error
        )


def save_question_check(
    job: GenerationJob, card_id: int, card_as_made: GeneratedCard, check: QuestionCheck
) -> None:
    """Change the card as the check says, unless the user got to it meanwhile."""
    with session_scope(job.session_factory) as db:
        # Also for a fair question, so that the job stops asking when the notes were deleted.
        get_source(db, job.source_key)
        card = db.get(Card, card_id)
        if not is_untouched(card, card_as_made.question, card_as_made.answer):
            return
        # What the reader is typing to the question on the screen must not be graded against another one.
        if is_being_asked(db, card_id, quiz_day_of(utc_now())):
            return

        if check.rewritten_card is not None:
            logger.info("Rewrote a question from %r to %r", card.question, check.rewritten_card.question)
            card.question = check.rewritten_card.question
            card.answer = check.rewritten_card.answer
            card.source_quote = check.rewritten_card.source_quote
        elif check.other_answer:
            set_card_aside(db, card, check.other_answer)
            logger.info("Left out a question with another right answer: %r", card.question)


def save_cards(job: GenerationJob, generated_cards: list[GeneratedCard]) -> list[int]:
    """Save the cards and return their ids, in the same order."""
    with session_scope(job.session_factory) as db:
        source = get_source(db, job.source_key)
        cards = [make_card(source, generated_card) for generated_card in generated_cards]
        db.add_all(cards)
        db.flush()
        card_ids = [card.id for card in cards]
        # Here and not in finish_job, which a job that crashes or is interrupted never reaches.
        if cards:
            allow_ai_questions_again(source.topic)
    job.cards_saved += len(card_ids)
    return card_ids


def make_card(source: NoteSource, generated_card: GeneratedCard, other_source_id: int | None = None) -> Card:
    """A new card from the LLM's output, due right away so it can appear in the next quiz.

    `other_source_id` is only for a card about two topics: the notes of the second one.
    """
    fsrs_state, due = new_card_schedule()
    return Card(
        topic_id=source.topic_id,
        source_id=source.id,
        other_source_id=other_source_id,
        kind=generated_card.kind,
        question=generated_card.question,
        answer=generated_card.answer,
        choices=generated_card.choices,
        content=generated_card.content,
        source_quote=generated_card.source_quote,
        ai_chosen=generated_card.ai_chosen,
        explanation=generated_card.explanation,
        web_url=generated_card.web_url,
        web_title=generated_card.web_title,
        fsrs_state=fsrs_state,
        due=due,
    )


# --- Comparisons with other topics -----------------------------------------------------------------


def make_comparisons(job: GenerationJob) -> None:
    """Ask the LLM to compare the sections that go together best, each section at most once."""
    sections = job.sections.copy()
    with session_scope(job.session_factory) as db:
        other_sections = find_sections_to_compare(db, job.topic_id)

    for _ in range(MAX_COMPARISONS):
        related = most_related_sections(sections, [other.text for other in other_sections])
        if related is None:
            return
        section, other_text = related
        other = next(other for other in other_sections if other.text == other_text)
        try:
            make_comparison(job, section, other)
        except LLMError as error:
            remember_error(job, error)

        sections = [unused for unused in sections if unused != section]
        other_sections = [unused for unused in other_sections if unused.text != other_text]


def make_comparison(job: GenerationJob, section: str, other: OtherSection) -> None:
    generated_card = generate_comparison(
        job.card_maker, job.topic_title, section, other.topic_title, other.text
    )
    if generated_card is None:
        return
    with session_scope(job.session_factory) as db:
        source = get_source(db, job.source_key)
        other_source = find_source(db, other.source_key)
        if other_source is None:
            return
        db.add(make_card(source, generated_card, other_source_id=other_source.id))
        db.flush()
        allow_ai_questions_again(source.topic)
    job.cards_saved += 1


# --- Questions from the timeline ------------------------------------------------------------------


def add_timeline_cards(session_factory: SessionFactory, topic_id: int) -> int:
    """Save the questions that the topic's timeline has and no card asks yet, some of them about it and
    another topic, and return how many. No model is asked. 0 for a topic that is gone or has no timeline any
    more.
    """
    # The lock is let go after the database has saved the cards, or two calls could make the same question.
    with _timeline_cards_lock, session_scope(session_factory) as db:
        topic = db.get(Topic, topic_id)
        if topic is None or not has_timeline(topic):
            return 0
        new_cards = new_timeline_cards(db, topic)
        db.add_all(
            make_card(new.notes, new.card, other_source_id=new.other_notes and new.other_notes.id)
            for new in new_cards
        )
        if new_cards:
            allow_ai_questions_again(topic)
    return len(new_cards)


# --- Progress and problems ------------------------------------------------------------------------


def find_source_key(session_factory: SessionFactory, source_id: int) -> SourceKey | None:
    with session_scope(session_factory) as db:
        source = db.get(NoteSource, source_id)
        return SourceKey(source.id, source.created_at) if source is not None else None


def get_source(db: Session, source_key: SourceKey) -> NoteSource:
    source = find_source(db, source_key)
    if source is None:
        raise NotesDeletedError
    return source


def remember_error(job: GenerationJob, error: LLMError) -> None:
    logger.warning("An LLM request for note source %s failed: %s", job.source_key.id, error)
    job.last_error = card_maker_problem(error)


def card_maker_problem(error: LLMError) -> str:
    """What the topic page says. It names the model to look at, as another one may check the answers."""
    return f"There is a problem with the model that makes the cards. {error}"


def mark_failed(session_factory: SessionFactory, source_key: SourceKey, message: str) -> None:
    with session_scope(session_factory) as db:
        source = find_source(db, source_key)
        if source is not None:
            source.status = SourceStatus.FAILED
            source.error = message


def mark_interrupted_sources_failed(session_factory: SessionFactory) -> None:
    """Called at startup and for a backup: notes still 'generating' in it have no thread any more, and
    neither has a search for AI-chosen questions or notes still being read for a timeline.
    """
    with session_scope(session_factory) as db:
        query = select(NoteSource).where(NoteSource.status.in_(UNFINISHED_STATUSES))
        for source in db.scalars(query):
            source.status = SourceStatus.FAILED
            source.error = AI_QUESTIONS_INTERRUPTED_MESSAGE if source.ai_chosen else INTERRUPTED_MESSAGE

        being_read = select(NoteSource).where(NoteSource.timeline_status == TimelineStatus.READING)
        for source in db.scalars(being_read):
            source.timeline_status = TimelineStatus.UNREAD
            source.timeline_error = TIMELINE_INTERRUPTED_MESSAGE
