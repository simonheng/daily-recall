"""Which sections of other topics to compare new notes with.

First the sections of all other topics are collected, without those already compared with this topic. Then the
pair that shares the most uncommon words is picked. This only picks candidates cheaply; the LLM decides
whether there is really something to compare.
"""

import re
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from quiz.library import SourceKey
from quiz.models import Card, NoteSource
from quiz.notes.chunking import split_into_sections
from quiz.notes.texts import quote_is_in_section
from quiz.question_types.kinds import Kind
from quiz.question_types.registry import load_content

MIN_WORD_LENGTH = 4
# Two sections that share fewer uncommon words than this are not about the same thing.
MIN_SHARED_WORDS = 3

# Words of four letters or more that say nothing about the subject of a text. Shorter words are never counted.
COMMON_WORDS_TEXT = """
about above according across after again against ahead almost alone along already also although always among
another anyone anything around away back became because become becomes been before began begin being believe
believed below better between beyond book books both bring brought call called came cannot case cases
certain chapter clear come comes common could course described describes despite different does doing done
down during each early either else enough especially even ever every everyone everything example explain
explained explains fact find first five following form found four from further gave general give given gives
goes going gone good great greater half have having hence here high himself however idea ideas important
indeed instead into itself just keep kept kind knew know known large last late later least left less like
likely little long longer look made main mainly make makes making many matter mean means might more moreover
most much must myself name named near nearly need needed needs never next none notes nothing often once only
onto order other others otherwise over part particular parts people perhaps person place point possible
probably quite rather really reason right said same says second section seem seemed seems seen shall should
show showed shows side similar simply since small some someone something sometimes soon still such take
taken takes than that their them themselves then there therefore these they thing things think this those
though thought three through throughout thus time times today together told took toward towards true turn
turned under until upon used uses using usually various very want wanted ways well went were what whatever
when where whether which while whole whom whose will with within without words work works would wrote year
years your yourself
"""
COMMON_WORDS = set(COMMON_WORDS_TEXT.split())


@dataclass
class OtherSection:
    """A section of another topic's notes."""

    text: str
    source_key: SourceKey
    topic_title: str


def find_sections_to_compare(db: Session, topic_id: int) -> list[OtherSection]:
    """The sections of all other topics, except those already compared with this topic.

    Without that exception, every upload to this topic could get another question about the same section.
    """
    compared_quotes = quotes_compared_with(db, topic_id)
    other_sources = db.scalars(select(NoteSource).where(NoteSource.topic_id != topic_id))
    return [
        OtherSection(section, SourceKey(other_source.id, other_source.created_at), other_source.topic.title)
        for other_source in other_sources
        for section in split_into_sections(other_source.text)
        if not any(quote_is_in_section(quote, section) for quote in compared_quotes)
    ]


def quotes_compared_with(db: Session, topic_id: int) -> list[str]:
    """The other topics' quotes in all comparisons with this topic, whichever of the two came first."""
    quotes = []
    for card in db.scalars(select(Card).where(Card.kind == Kind.COMPARE_TOPICS)):
        if card.topic_id == topic_id:
            quotes.append(load_content(card).other_quote)
        elif card.other_source is not None and card.other_source.topic_id == topic_id:
            quotes.append(card.source_quote)
    return quotes


def most_related_sections(sections: list[str], other_sections: list[str]) -> tuple[str, str] | None:
    """The section of each topic that go together best, or None when nothing meaningful is shared."""
    words_by_section = {section: uncommon_words(section) for section in sections + other_sections}
    section_counts = Counter(word for words in words_by_section.values() for word in words)

    best_pair = None
    best_score = 0.0
    for section in sections:
        for other_section in other_sections:
            shared_words = words_by_section[section] & words_by_section[other_section]
            if len(shared_words) < MIN_SHARED_WORDS:
                continue
            # A word that appears in many sections says little about what makes these two alike.
            score = sum(1 / section_counts[word] for word in shared_words)
            if score > best_score:
                best_pair = (section, other_section)
                best_score = score
    return best_pair


def uncommon_words(section: str) -> set[str]:
    """The words that tell what a section is about, in lower case and without a plural "s"."""
    words = re.findall(r"[^\W\d_]+", section.lower())
    return {word.removesuffix("s") for word in words if is_uncommon(word)}


def is_uncommon(word: str) -> bool:
    return len(word) >= MIN_WORD_LENGTH and word not in COMMON_WORDS
