"""How a section's cards are put to a model in one request, and how its answer about each of them is read.

The importance rating (importance.py) and the check for fair questions (fairness.py) both ask this way.
"""

from quiz.cards.checks import GeneratedCard
from quiz.llm.base import LLMError
from quiz.llm.card_prompts import MAX_CARDS_PER_SECTION
from quiz.llm.schemas import one_of

# For the schema of an answer about these cards.
CARD_NUMBER = one_of([str(number) for number in range(1, MAX_CARDS_PER_SECTION + 1)])

# The tags around the cards also let the mock provider (quiz/llm/mock.py) read them back out.
CARDS_USER_PROMPT = """\
Title: {topic_title}

<cards>
{cards}
</cards>"""


def cards_user_prompt(topic_title: str, cards: list[GeneratedCard]) -> str:
    return CARDS_USER_PROMPT.format(topic_title=topic_title, cards=_numbered_lines(cards))


def items_by_position(response: dict, card_count: int) -> dict[int, dict]:
    """What the answer says about each card, by the card's position. A card may be missing.

    Raises LLMError when the answer has another form, or its numbers do not fit the cards: then it is not
    clear which cards it means.
    """
    items = response.get("cards")
    if not isinstance(items, list):
        raise LLMError("The model's answer has no list of cards.")

    items_found = {}
    for item in items:
        position = _position(item, card_count)
        if position in items_found:
            raise LLMError("The model answered about the same card twice.")
        items_found[position] = item
    return items_found


def _numbered_lines(cards: list[GeneratedCard]) -> str:
    """One line per card, also when its question or answer has several."""
    return "\n".join(
        f"{number}. {_on_one_line(card.question)} -> {_on_one_line(card.answer)}"
        for number, card in enumerate(cards, start=1)
    )


def _on_one_line(text: str) -> str:
    return " ".join(text.splitlines())


def _position(item: object, card_count: int) -> int:
    """The position of the card that one item of the answer is about."""
    number = item.get("number") if isinstance(item, dict) else None
    # A list, because whatever the model wrote can be looked up in it without another error.
    numbers = [str(position + 1) for position in range(card_count)]
    if number not in numbers:
        raise LLMError("The model's card numbers do not fit the cards.")
    return numbers.index(number)
