"""Helpers that put topics, notes and cards into a test database."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.orm import Session

from quiz.models import Card, NoteSource, SourceStatus, TimelineEntry, Topic
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import TYPES_BY_KIND
from quiz.scheduler import new_card_schedule
from tests.raw_cards import SEARCHED_PAGE

# One example per kind that has content.
CONTENT_EXAMPLES = {
    Kind.ORDER_EVENTS: {
        "events": [
            {"text": "Ashur becomes a city", "quote": "Ashur grew into a city first."},
            {"text": "Nineveh becomes the capital", "quote": "Later Nineveh became the capital."},
            {"text": "Nineveh is destroyed", "quote": "In the end Nineveh was destroyed."},
        ]
    },
    Kind.MATCH_PAIRS: {
        "pairs": [
            {"left": "Zeno", "right": "Founded the Stoa", "quote": "Zeno founded the Stoa."},
            {"left": "Seneca", "right": "Taught Nero", "quote": "Seneca was the teacher of Nero."},
            {"left": "Epictetus", "right": "Was a slave", "quote": "Epictetus had been a slave."},
        ]
    },
    Kind.TIMELINE_ORDER: {
        "things": [
            {
                "name": "Henry VII",
                "when": "from 1485 to 1509",
                "quote": "Henry VII ruled from 1485 to 1509.",
            },
            {
                "name": "Henry VIII",
                "when": "from 1509 to 1547",
                "quote": "Henry VIII ruled from 1509 to 1547.",
            },
            {
                "name": "Edward VI",
                "when": "from 1547 to 1553",
                "quote": "Edward VI ruled from 1547 to 1553.",
            },
        ]
    },
    Kind.SAME_TIME: {
        # The one asked about, the right choice and three wrong ones.
        "things": [
            {
                "name": "Henry VIII",
                "when": "from 1509 to 1547",
                "quote": "Henry VIII ruled from 1509 to 1547.",
            },
            {"name": "Francis I", "when": "from 1515 to 1547", "quote": "Francis I ruled from 1515 to 1547."},
            {"name": "Clovis", "when": "from 481 to 511", "quote": "Clovis ruled from 481 to 511."},
            {"name": "Charlemagne", "when": "from 768 to 814", "quote": "Charlemagne ruled from 768 to 814."},
            {"name": "Louis XIV", "when": "from 1643 to 1715", "quote": "Louis XIV ruled from 1643 to 1715."},
        ],
    },
    Kind.SORT_GROUPS: {
        "groups": ["Stoics", "Epicureans"],
        "statements": [
            {"text": "Virtue is the only good", "group": "Stoics", "quote": "For Stoics only virtue counts."},
            {"text": "Pleasure is the goal", "group": "Epicureans", "quote": "Epicureans seek pleasure."},
            {"text": "Public life is a duty", "group": "Stoics", "quote": "Stoics took part in politics."},
            {"text": "Live unnoticed", "group": "Epicureans", "quote": "Epicureans lived in a garden."},
        ],
    },
    Kind.SPOT_MISTAKE: {
        "passage": "Things themselves do not touch the soul in any way.",
        "original_phrase": "the soul",
        "wrong_phrase": "our body",
    },
    Kind.WHO_AM_I: {
        "clues": [
            {"text": "I wrote only for myself.", "quote": "Marcus Aurelius meant his notes for nobody else."},
            {"text": "I ruled an empire.", "quote": "He was emperor from 161 to 180."},
            {"text": "I was a Stoic on the throne of Rome.", "quote": "Stoicism shaped how he governed."},
        ]
    },
    Kind.COMPARE_TOPICS: {"other_quote": "the just man is happy even on the rack"},
}

MULTIPLE_CHOICE_EXAMPLE = ["Our judgements", "Other people", "Bad luck", "The gods"]


def make_topic(
    db: Session,
    title: str = "Meditations",
    author: str = "Marcus Aurelius",
    categories: Sequence[str] = (),
) -> Topic:
    topic = Topic(title=title, author=author, categories=list(categories))
    db.add(topic)
    db.flush()
    return topic


def make_source(
    db: Session,
    topic: Topic,
    text: str = "Some notes.",
    status: str = SourceStatus.DONE,
    ai_chosen: bool = False,
) -> NoteSource:
    source = NoteSource(topic_id=topic.id, name="Pasted notes", text=text, status=status, ai_chosen=ai_chosen)
    db.add(source)
    db.flush()
    return source


def make_card(
    db: Session,
    source: NoteSource,
    kind: str = Kind.FREE_TEXT,
    question: str = "Where does our disturbance come from?",
    answer: str = "From our own judgements.",
    choices: list[str] | None = None,
    content: dict | None = None,
    source_quote: str = "our disturbance comes only from our own judgements",
    other_source: NoteSource | None = None,
    ai_chosen: bool = False,
    explanation: str = "",
    web_url: str = "",
    web_title: str = "",
    due: datetime | None = None,
    review_count: int = 0,
    suspended: bool = False,
    created_at: datetime | None = None,
) -> Card:
    """A new card. Without `due` and `created_at` it is due and made now."""
    fsrs_state, due_now = new_card_schedule()
    card = Card(
        topic_id=source.topic_id,
        source_id=source.id,
        other_source_id=other_source.id if other_source is not None else None,
        kind=kind,
        question=question,
        answer=answer,
        choices=choices,
        content=content,
        source_quote=source_quote,
        ai_chosen=ai_chosen,
        explanation=explanation,
        web_url=web_url,
        web_title=web_title,
        fsrs_state=fsrs_state,
        due=due or due_now,
        review_count=review_count,
        suspended=suspended,
        created_at=created_at,
    )
    db.add(card)
    db.flush()
    return card


def make_ai_chosen_card(
    db: Session, source: NoteSource, question: str = "Which of these did cooks in ancient Rome not have?"
) -> Card:
    """A card with a fact from the internet: multiple choice, explained, with a link and without a quote."""
    return make_card(
        db,
        source,
        Kind.MULTIPLE_CHOICE,
        question=question,
        answer="Tomatoes",
        choices=["Olive oil", "Garlic", "Tomatoes", "Cheese"],
        source_quote="",
        ai_chosen=True,
        explanation="Tomatoes come from the Americas.",
        web_url="https://www.example.com/tomatoes",
        web_title="History of the tomato",
    )


def timeline_entry(
    name: str,
    start: int | None,
    end: int | None = None,
    kind: str = "ruled",
    group: str = "Kings of England",
    precision: str = "year",
    web: bool = False,
) -> TimelineEntry:
    """A thing of the timeline as it is saved, of notes that say "<name>: from <start> to <end>.". With `web`
    its years are from the internet.
    """
    if kind == "event" and end is None:
        end = start
    when = "" if start is None else f"from {start} to {end}"
    return TimelineEntry(
        kind=kind,
        group_name=group if kind in ("ruled", "lived", "worked") else "",
        name=name,
        when_text=when,
        start_year=start,
        end_year=end,
        precision=precision,
        quote=f"{name}: {when}.",
        web_url=SEARCHED_PAGE if web else "",
        web_title="List of kings" if web else "",
    )


def make_example_card(db: Session, kind: str, topic: Topic | None = None) -> Card:
    """A complete card of any kind. A comparison is made with a second topic, The Republic."""
    source = make_source(db, topic or make_topic(db))
    content = CONTENT_EXAMPLES.get(kind)

    if kind == Kind.MULTIPLE_CHOICE:
        return make_card(db, source, kind, answer="Our judgements", choices=MULTIPLE_CHOICE_EXAMPLE)
    if kind == Kind.COMPARE_TOPICS:
        other_source = make_source(db, make_topic(db, title="The Republic", author="Plato"))
        return make_card(db, source, kind, content=content, other_source=other_source)
    if kind == Kind.DEFEND_VIEW:
        return make_card(db, source, kind, question="Nobody else can harm you.")
    if kind == Kind.FREE_TEXT:
        return make_card(db, source, kind)

    # The other kinds have all their quotes in the content.
    content_model = TYPES_BY_KIND[kind].model_validate(content)
    source_quote = "\n".join(content_model.quotes())
    question, answer = "What goes where?", content_model.solution()
    if answer is None:
        # A type with an answer of its own, such as "Who or what am I?".
        question, answer = content_model.standard_question or question, "Marcus Aurelius"
    return make_card(
        db,
        source,
        kind,
        question,
        answer,
        choices=content_model.choices(),
        content=content,
        source_quote=source_quote,
    )


def add_left_out_cards(
    db: Session, source: NoteSource, count: int = 1, question: str = "A small detail?", other_answer: str = ""
) -> list[Card]:
    """Without another answer the cards are small details."""
    cards = [make_card(db, source, question=question) for _ in range(count)]
    for card in cards:
        card.set_aside, card.other_answer = True, other_answer
    db.commit()
    return cards
