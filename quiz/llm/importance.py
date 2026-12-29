"""Ask the card maker which normal cards of a section are about small details, which the quiz leaves out.

Of the steps that make cards, only this one lets the model use what it knows besides the notes: it only
chooses between cards, and changes no question, answer or quote. "Importance", because "rating" already means
how well the reader knew a card.
"""

from quiz.cards.checks import GeneratedCard
from quiz.llm.base import LLMError, LLMProvider
from quiz.llm.card_prompts import MAX_CARDS_PER_SECTION
from quiz.llm.schemas import TEXT, list_of, object_with, one_of

# The rating of a detail. 2 is good to know, 3 changes how you see the subject.
MINOR = "1"

# Wrapped as it was when it was tried, so some lines are long.
IMPORTANCE_SYSTEM_PROMPT = """\
You judge quiz cards that were made from someone's reading notes. The reader is curious but no specialist and has
little time, so only facts and ideas worth carrying around for years deserve a place.

Look at each card from the outside, with everything you know about the subject and the wider world, not only
from the notes. Rate it:
- "3": it changes how you see the period, the person or the subject, or explains much else.
- "2": good to know: it makes the bigger picture clearer.
- "1": a detail: a name, number, title or side remark that explains nothing else.
Something surprising about how people lived or thought can be a 3, also when it is not a famous event. For a book
of ideas, the bigger picture is the book's argument and what it still means to a reader.

First give a "reason" of at most 12 words, then the "rating". Rate every card, in the same order.
Answer in JSON, for example: {"cards": [{"number": "1", "reason": "...", "rating": "2"}]}"""  # noqa: E501

# In this order, so that the model thinks before it rates.
IMPORTANCE_SCHEMA = object_with(
    cards=list_of(
        object_with(
            number=one_of([str(number) for number in range(1, MAX_CARDS_PER_SECTION + 1)]),
            reason=TEXT,
            rating=one_of([MINOR, "2", "3"]),
        ),
        max_items=MAX_CARDS_PER_SECTION,
    )
)

# The tags around the cards also let the mock provider (quiz/llm/mock.py) read them back out.
IMPORTANCE_USER_PROMPT = """\
Title: {topic_title}

<cards>
{cards}
</cards>"""


def find_minor_cards(provider: LLMProvider, topic_title: str, cards: list[GeneratedCard]) -> dict[int, str]:
    """The positions in `cards` of the ones that are about a small detail, each with the model's reason.

    A card that the answer skips is not one of them. Raises LLMError when the LLM fails, or when the numbers
    in its answer do not fit the cards: then it is not clear which cards it means.
    """
    user_prompt = IMPORTANCE_USER_PROMPT.format(topic_title=topic_title, cards=_numbered_lines(cards))
    response = provider.complete_json(IMPORTANCE_SYSTEM_PROMPT, user_prompt, IMPORTANCE_SCHEMA)
    ratings = response.get("cards")
    if not isinstance(ratings, list):
        raise LLMError("The model's answer has no list of ratings.")

    minor_cards = {}
    rated_positions = set()
    for rating in ratings:
        position = _rated_position(rating, len(cards))
        if position in rated_positions:
            raise LLMError("The model rated the same card twice.")
        rated_positions.add(position)
        if rating.get("rating") == MINOR:
            minor_cards[position] = str(rating.get("reason", ""))
    return minor_cards


def _numbered_lines(cards: list[GeneratedCard]) -> str:
    """One line per card, also when its question or answer has several."""
    return "\n".join(
        f"{number}. {_on_one_line(card.question)} -> {_on_one_line(card.answer)}"
        for number, card in enumerate(cards, start=1)
    )


def _on_one_line(text: str) -> str:
    return " ".join(text.splitlines())


def _rated_position(rating: object, card_count: int) -> int:
    """The position of the card that one rating of the answer is about."""
    number = rating.get("number") if isinstance(rating, dict) else None
    # A list, because whatever the model wrote can be looked up in it without another error.
    numbers = [str(position + 1) for position in range(card_count)]
    if number not in numbers:
        raise LLMError("The model's ratings do not fit the cards.")
    return numbers.index(number)
