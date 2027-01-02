"""The questions that come from the timelines of the topics. No model is asked: the app compares the years.
Some are about one topic, and some about two of them.

A question is a snapshot with its own names, times and quotes, which were checked when the notes were read. So
nothing that happens to the timeline later changes it. A time that was found on the internet keeps its link,
and marks the question as AI-chosen. Which things go in one question is in quiz/timeline/ordering.py, and for
two topics in quiz/timeline/between_topics.py.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from quiz.cards.checks import GeneratedCard
from quiz.cards.states import all_cards_of_topic
from quiz.models import Card, NoteSource, TimelineEntry, TimelineKind, Topic
from quiz.notes.texts import contains_words, simplified_text
from quiz.preferences import Preferences, load_preferences
from quiz.question_types.base import QuestionType
from quiz.question_types.kinds import Kind
from quiz.question_types.match_pairs import MatchPairs
from quiz.question_types.order_events import OrderEvents
from quiz.question_types.registry import load_content
from quiz.question_types.same_time import SameTime
from quiz.question_types.timeline_order import TimedThing, TimelineOrder
from quiz.timeline.between_topics import closest_four, same_time_choices, things_for_both
from quiz.timeline.database import (
    other_timeline_topics,
    timeline_cards_between_topics,
    timeline_entries_of_topic,
)
from quiz.timeline.entries import PEOPLE_KINDS, merged_entries
from quiz.timeline.ordering import groups_of

# Of each sort of question about two topics, how many one tap makes at most.
MOST_BETWEEN_TOPICS = 2

WHAT_CAME_FIRST = "What came first?"
# A question of "Around the same time". `about` is the title of the topic of the choices.
AROUND_WORDS = "{about}: {asked_for} around the time of {name}?"
ASKED_FOR = {
    TimelineKind.RULED: "who ruled",
    TimelineKind.LIVED: "who lived",
    TimelineKind.WORKED: "who worked",
    TimelineKind.EVENT: "what happened",
    TimelineKind.PERIOD: "which empire or age was there",
}

# `about` is the group of the people, or the title of the topic.
QUESTION_WORDS = {
    TimelineKind.RULED: "{about}: who ruled when?",
    TimelineKind.LIVED: "{about}: who lived when?",
    TimelineKind.WORKED: "{about}: who worked when?",
    TimelineKind.EVENT: "{about}: what happened when?",
    TimelineKind.PERIOD: "{about}: which was when?",
}


@dataclass(frozen=True)
class NewTimelineCard:
    # The notes it belongs to: the newest ones of the topic that it quotes.
    notes: NoteSource
    card: GeneratedCard
    # For a question about two topics: the newest notes of the other one that it quotes.
    other_notes: NoteSource | None = None


def new_timeline_cards(db: Session, topic: Topic) -> list[NewTimelineCard]:
    """The questions that the topic does not have yet, not saved: those within it, and then a few about it and
    another topic with a timeline.
    """
    preferences = load_preferences(db)
    return _cards_within(db, topic, preferences.ai_chosen_on) + _cards_between(db, topic, preferences)


def _cards_within(db: Session, topic: Topic, ai_chosen_on: bool) -> list[NewTimelineCard]:
    # A question about two topics asks nothing of this one alone.
    cards = [card for card in all_cards_of_topic(db, topic.id) if card.other_source_id is None]
    questions = questions_about(topic.title, timeline_entries_of_topic(topic), cards, ai_chosen_on)
    return [NewTimelineCard(_newest_notes(topic, group), question) for group, question in questions]


def _newest_notes(topic: Topic, things: list[TimelineEntry]) -> NoteSource:
    """The newest notes of the topic that hold one of `things`, of which at least one is from the topic."""
    quoted = {thing.source_id for thing in things}
    return [notes for notes in topic.notes if notes.id in quoted][-1]


# --- About two topics ------------------------------------------------------------------------------

# A new question about two topics: the things it asks, its content and its question.
FoundQuestion = tuple[list[TimelineEntry], QuestionType, str]


def _cards_between(db: Session, topic: Topic, preferences: Preferences) -> list[NewTimelineCard]:
    """At most MOST_BETWEEN_TOPICS questions of each sort, with the newest of the other topics first. A thing
    is asked once in each sort by the same two topics, whichever of them the card belongs to.
    """
    cards = timeline_cards_between_topics(db, topic.id)
    if not preferences.ai_chosen_on:
        cards = [card for card in cards if not card.ai_chosen]
    next_questions = {Kind.TIMELINE_ORDER: _next_came_first, Kind.SAME_TIME: _next_same_time}
    # Switched off, these would not be asked. So none are made, and none are missing.
    if Kind.SAME_TIME in preferences.switched_off_kinds:
        del next_questions[Kind.SAME_TIME]

    new_cards: list[NewTimelineCard] = []
    for other in other_timeline_topics(db, topic):
        contents = [
            load_content(card) for card in cards if other.id in (card.topic_id, card.other_source.topic_id)
        ]
        things = _things_for_both(topic, other, preferences.ai_chosen_on)
        other_things = _things_for_both(other, topic, preferences.ai_chosen_on)
        titles = {notes.id: owner.title for owner in (topic, other) for notes in owner.notes}

        for kind, next_question in next_questions.items():
            while sum(new.card.kind == kind for new in new_cards) < MOST_BETWEEN_TOPICS:
                found = next_question(things, other_things, contents, titles)
                if found is None:
                    break
                asked, content, question = found
                contents.append(content)
                notes, other_notes = _newest_notes(topic, asked), _newest_notes(other, asked)
                new_cards.append(NewTimelineCard(notes, _card(content, question), other_notes))
    return new_cards


def _things_for_both(topic: Topic, other: Topic, ai_chosen_on: bool) -> list[TimelineEntry]:
    entries = timeline_entries_of_topic(topic)
    if not ai_chosen_on:
        entries = [entry for entry in entries if not entry.web_url]
    return things_for_both(entries, timeline_entries_of_topic(other))


def _next_came_first(
    things: list[TimelineEntry],
    other_things: list[TimelineEntry],
    contents: list[QuestionType],
    titles: dict[int, str],
) -> FoundQuestion | None:
    """A "What came first?" about things that none of `contents` asks, or None when there is none."""
    asked = [timed for c in contents if isinstance(c, TimelineOrder) for timed in c.things]
    four = closest_four(_not_asked(things, asked), _not_asked(other_things, asked))
    if not four:
        return None
    content = TimelineOrder(things=[_timed(one, titles) for one in four], shows_years=False)
    return four, content, WHAT_CAME_FIRST


def _next_same_time(
    things: list[TimelineEntry],
    other_things: list[TimelineEntry],
    contents: list[QuestionType],
    titles: dict[int, str],
) -> FoundQuestion | None:
    """An "Around the same time" of which neither what it asks about nor the right choice is one of those in
    `contents`, or None when there is none.
    """
    asked = [timed for c in contents if isinstance(c, SameTime) for timed in c.things[:2]]
    free, other_free = _not_asked(things, asked), _not_asked(other_things, asked)
    turns = [(about, other_free, other_things) for about in free]
    turns += [(about, free, things) for about in other_free]
    # Those with years of the notes are asked about first.
    for about, may_be_right, others in sorted(turns, key=lambda turn: bool(turn[0].web_url)):
        choices = same_time_choices(about, may_be_right, others)
        if choices:
            group = [about, *choices]
            content = SameTime(things=[_timed(one, titles) for one in group])
            return group, content, _around_words(about, choices[0], titles)
    return None


def _not_asked(things: list[TimelineEntry], asked: list[TimedThing]) -> list[TimelineEntry]:
    return [thing for thing in things if not any(_is_about(timed, thing) for timed in asked)]


def _around_words(about: TimelineEntry, right: TimelineEntry, titles: dict[int, str]) -> str:
    # The names of events and periods come in many forms, and quotation marks let each of them read well.
    name = about.name if about.kind in PEOPLE_KINDS else f"“{about.name}”"
    return AROUND_WORDS.format(about=titles[right.source_id], asked_for=ASKED_FOR[right.kind], name=name)


# --- About one topic --------------------------------------------------------------------------------


def questions_about(
    topic_title: str, entries: list[TimelineEntry], cards: list[Card], ai_chosen_on: bool = True
) -> list[tuple[list[TimelineEntry], GeneratedCard]]:
    """The questions about `entries`, which are in the order they were read, each with the things it asks.

    A question is only made when it has a thing whose time none of `cards` asks yet, removed ones too. With
    AI-chosen questions off, AI-chosen cards are not asked: then only years of the notes are used, and those
    cards count as asking nothing.
    """
    if not ai_chosen_on:
        entries = [entry for entry in entries if not entry.web_url]
        cards = [card for card in cards if not card.ai_chosen]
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
    # For a year of the internet, the sentence of the notes has no time.
    if isinstance(content, OrderEvents) and not thing.web_url:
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
    content = TimelineOrder(things=[_timed(thing) for thing in group])
    first = group[0]
    return _card(content, QUESTION_WORDS[first.kind].format(about=first.group_name or topic_title))


def _timed(thing: TimelineEntry, titles: dict[int, str] | None = None) -> TimedThing:
    """The thing as a card holds it. `titles` gives the title of the topic by the id of the notes, for a card
    about two topics.
    """
    return TimedThing(
        name=thing.name,
        when=thing.when_text,
        quote=thing.quote,
        web_url=thing.web_url or "",
        web_title=thing.web_title or "",
        topic_title=titles[thing.source_id] if titles else "",
    )


def _card(content: QuestionType, question: str) -> GeneratedCard:
    return GeneratedCard(
        kind=content.kind,
        question=question,
        answer=content.solution(),
        choices=content.choices(),
        source_quote="\n".join(content.quotes()),
        content=content.model_dump(),
        ai_chosen=bool(content.web_sources()),
    )
