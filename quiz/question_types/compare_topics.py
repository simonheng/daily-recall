"""Compare across topics: a question that links the notes of two topics, graded by the LLM."""

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.schemas import TEXT, object_with
from quiz.models import Card
from quiz.notes.texts import quote_is_in_section
from quiz.question_types.base import CleanText, TypedQuestion
from quiz.question_types.kinds import Kind

EXAMPLE_FIRST_NOTES = "Plato wants philosophers to rule, because only they know what is good."
EXAMPLE_SECOND_NOTES = (
    "Machiavelli says that a prince who wants to keep his power must learn how not to be good."
)

COMPARISON_PROMPT = CardPrompt(
    instructions="""\
You get two sets of notes, each with a title. Make one card that links them: a difference, a likeness, or
how one idea sheds light on the other.
- "question": a question that can only be answered with both sets of notes. Name both titles or their
  subjects in it.
- "answer": the answer in 2 or 3 sentences, with something from each set.
- "source_quote": a quote from the first notes.
- "other_quote": a quote from the second notes.

If the two sets only share a few words and not a subject, answer {"cards": []}.
""",
    example_notes=(
        f"First title: The Republic\nFirst notes:\n{EXAMPLE_FIRST_NOTES}\n"
        f"Second title: The Prince\nSecond notes:\n{EXAMPLE_SECOND_NOTES}"
    ),
    example_cards=[
        {
            "question": "What should a ruler know, according to The Republic and according to The Prince?",
            "answer": (
                "In The Republic a ruler has to know what is good. In The Prince he has to know how not to "
                "be good, because otherwise he loses his power."
            ),
            "source_quote": "Plato wants philosophers to rule, because only they know what is good.",
            "content": {"other_quote": "must learn how not to be good"},
        }
    ],
    card_schema=object_with(
        question=TEXT,
        answer=TEXT,
        source_quote=TEXT,
        content=object_with(other_quote=TEXT),
    ),
)

# The mock provider (quiz/llm/mock.py) reads the notes of both topics back out of the tags.
COMPARISON_USER_PROMPT = """\
First title: {topic_title}

First notes:
<section>
{section}
</section>

Second title: {other_topic_title}

Second notes:
<other_section>
{other_section}
</other_section>

Make the card that compares these notes."""


class CompareTopics(TypedQuestion):
    kind = Kind.COMPARE_TOPICS
    label = "Compare across topics"
    is_long = True

    # From the second topic (`Card.other_source`). The first topic's quote is `Card.source_quote`.
    other_quote: CleanText

    def problem_in_new_card(self, answer: str, section: str, other_section: str) -> str:
        if not quote_is_in_section(self.other_quote, other_section):
            return f"this quote is not in the other topic's notes: {self.other_quote}"
        return ""

    def quotes_for_grading(self, card: Card) -> str:
        """The quotes of both topics, each with its title."""
        assert card.other_source is not None, "A comparison always has a second topic."
        return f"{card.topic.title}: {card.source_quote}\n{card.other_source.topic.title}: {self.other_quote}"
