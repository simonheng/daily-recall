"""The questions that come from the timeline of a topic. No model is asked: the app compares the years.

A question is a snapshot with its own names, times and quotes, which were checked when the notes were read. So
nothing that happens to the timeline later changes it. Which things go in one question is in quiz/timeline.py.
"""

from sqlalchemy.orm import Session

from quiz.cards.checks import GeneratedCard
from quiz.library import all_cards_of_topic, timeline_entries_of_topic
from quiz.models import Card, NoteSource, TimelineEntry, TimelineKind, Topic
from quiz.notes.texts import contains_words, simplified_text
from quiz.question_types.base import QuestionType
from quiz.question_types.match_pairs import MatchPairs
from quiz.question_types.order_events import OrderEvents
from quiz.question_types.registry import load_content
from quiz.question_types.timeline_order import TimedThing, TimelineOrder
from quiz.timeline import groups_of, merged_entries

# `about` is the group of the people, or the title of the topic.
QUESTION_WORDS = {
    TimelineKind.RULED: "{about}: who ruled when?",
    TimelineKind.LIVED: "{about}: who lived when?",
    TimelineKind.WORKED: "{about}: who worked when?",
    TimelineKind.EVENT: "{about}: what happened when?",
    TimelineKind.PERIOD: "{about}: which was when?",
}


def new_timeline_cards(db: Session, topic: Topic) -> list[tuple[NoteSource, GeneratedCard]]:
    """The questions that the topic does not have yet, not saved, each with the notes it belongs to: the
    newest ones that it quotes.
    """
    notes_by_id = {notes.id: notes for notes in topic.notes}
    entries = timeline_entries_of_topic(topic)
    questions = questions_about(topic.title, entries, all_cards_of_topic(db, topic.id))
    return [(notes_by_id[max(thing.source_id for thing in group)], question) for group, question in questions]


def questions_about(
    topic_title: str, entries: list[TimelineEntry], cards: list[Card]
) -> list[tuple[list[TimelineEntry], GeneratedCard]]:
    """The questions about `entries`, which are in the order they were read, each with the things it asks.

    A question is only made when it has a thing whose time none of `cards` asks yet, removed ones too.
    """
    in_read_order = sorted(merged_entries(entries), key=entries.index)
    # Read once, as the page of the topic asks for this too.
    asking = [load_content(card) for card in cards]
    questions = []
    for group in groups_of(in_read_order):
        if all(any(_asks_time_of(content, thing) for content in asking) for thing in group):
            continue
        question = _question(topic_title, group)
        questions.append((group, question))
        asking.append(load_content(question))
    return questions


def _asks_time_of(content: QuestionType, thing: TimelineEntry) -> bool:
    if isinstance(content, TimelineOrder):
        return any(_is_about(timed, thing) for timed in content.things)
    if isinstance(content, OrderEvents):
        # The same sentence, of which one of the two may quote less.
        return any(
            contains_words(quote, thing.quote) or contains_words(thing.quote, quote)
            for quote in content.quotes()
        )
    if isinstance(content, MatchPairs):
        # The name and its time must be in the same pair.
        pairs = (f"{pair.left}, {pair.right}" for pair in content.pairs)
        return any(
            contains_words(pair, thing.name) and contains_words(pair, thing.when_text) for pair in pairs
        )
    return False


def _is_about(timed: TimedThing, thing: TimelineEntry) -> bool:
    """The same name, or the same time in the same sentence, as the name may have been changed by hand."""
    if simplified_text(timed.name) == simplified_text(thing.name):
        return True
    return (simplified_text(timed.quote), simplified_text(timed.when)) == (
        simplified_text(thing.quote),
        simplified_text(thing.when_text),
    )


def _question(topic_title: str, group: list[TimelineEntry]) -> GeneratedCard:
    content = TimelineOrder(
        things=[TimedThing(name=thing.name, when=thing.when_text, quote=thing.quote) for thing in group]
    )
    first = group[0]
    return GeneratedCard(
        kind=content.kind,
        question=QUESTION_WORDS[first.kind].format(about=first.group_name or topic_title),
        answer=content.solution(),
        choices=None,
        source_quote="\n".join(content.quotes()),
        content=content.model_dump(),
    )
