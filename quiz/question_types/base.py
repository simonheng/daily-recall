"""What every question type has, and what it can have.

Every card has a question, an answer and a quote in columns of the database, and the code that all cards
share works with those. A type class only describes what is EXTRA compared to such a normal card. Free text
is the normal card, so its class is empty.

Apart from `kind` and `label`, everything QuestionType declares is a question the app asks about a card. The
default answer is "nothing special", and a type only writes its own when it has something to say. To some
questions only one type has an answer. They are here so that the shared code never has to ask
`if kind == ...` for them.

A question type is a class, and an object of it is the content of one card: `SortGroups(groups=...)`. Its
fields are what is stored as JSON in `Card.content`. Creating the object checks the content, and raises
pydantic's ValidationError (a ValueError) when something is wrong. What needs the notes or the answer, or only
holds for new cards, is checked later: quiz.cards.checks and quiz.cards.editing ask the type then. Don't move
such a check into the creation of the object: cards the user edited that way would no longer load.

Store the content with `card.content = content.model_dump() or None`, and read it back with
`load_content(card)` from quiz/question_types/registry.py.
"""

from dataclasses import dataclass
from typing import Annotated, ClassVar, Self

from pydantic import AfterValidator, BaseModel, ValidationError

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.puzzle_checks import PuzzleCheckPrompt
from quiz.models import Card
from quiz.notes.texts import one_line, simplified_text
from quiz.question_types.kinds import Kind


@dataclass(frozen=True)
class WebPage:
    """A page on the internet that says something that is not in the notes."""

    url: str
    title: str


class QuestionType(BaseModel):
    """The base of all question types: a normal card, with nothing special."""

    # Every type must set these two. quiz/question_types/registry.py checks that when the app starts.
    kind: ClassVar[Kind]
    label: ClassVar[str]

    # Does it always ask the same, so the LLM need not write a question? Who am I does: "Who or what am I?"
    standard_question: ClassVar[str] = ""
    # Is it made one card at a time, with a prompt of its own? Order events is. These types take turns, one
    # per section of the notes.
    special_prompt: ClassVar[CardPrompt | None] = None
    # Does the LLM judge a new card as a puzzle before it is saved? Match pairs and defend a view do: the
    # app's own checks can't tell whether a puzzle or a view makes sense. (The answer of a free-text card is
    # judged in another way, see free_text.py.)
    puzzle_check: ClassVar[PuzzleCheckPrompt | None] = None
    # Does it take a while to answer, as defend a view does? At most one a day, as the last card of the quiz.
    is_long: ClassVar[bool] = False
    # Is it made from the timeline of a topic, without a model? Such a card is listed apart, and "Regenerate
    # cards" leaves it: what was read for the timeline stays too.
    from_timeline: ClassVar[bool] = False
    # Would the topic's title give the answer away? For who am I it can, so it is only shown with the answer.
    hides_topic_title: ClassVar[bool] = False

    # --- Making a card ---

    def quotes(self) -> list[str]:
        """Which quotes of the notes does the content hold? Order events: one per event. Empty when the only
        one is `Card.source_quote`.

        A new card must find them in its own notes. A question about two topics made from timelines has the
        quotes of both topics here, each checked when its notes were read for the timeline. Use
        `other_quotes()` only for quotes that a new card must find in the second topic's notes, as compare
        across topics does."""
        return []

    def with_quotes(self, quotes: list[str]) -> Self:
        """What is the content with other quotes, one for every one of `quotes()` in that order? Returns a
        copy. A new card gets the words of the notes this way, when the model changed one."""
        return self

    def other_quotes(self) -> list[str]:
        """Which quotes must be in a second topic's notes? Compare across topics: one."""
        return []

    def with_other_quotes(self, quotes: list[str]) -> Self:
        """Like `with_quotes`, for `other_quotes()`."""
        return self

    def solution(self) -> str | None:
        """What is the answer in words, for `Card.answer`? Sort into groups: each group with its statements.
        None when the card has an answer of its own."""
        return None

    def problem_in_new_card(self, answer: str, section: str) -> str:
        """Why can't a card from the LLM or a file be used? "" when it is fine.
        Match pairs: a match contains the name of an item."""
        return ""

    def puzzle_text(self, answer: str) -> str:
        """How does the LLM read the card when it judges it with `puzzle_check`? Without the question.
        Match pairs: each item with its match. Defend a view: the answer."""
        return ""

    def web_sources(self) -> dict[str, WebPage]:
        """Which parts of the answer are not from the notes but from a page on the internet, by their text?
        Timeline: a time that the notes don't have."""
        return {}

    def choices(self) -> list[str] | None:
        """Which choices does the content give the card, for `Card.choices`? Around the same time: four names.
        None when the card has choices of its own, or none."""
        return None

    def dated_lines(self) -> list[str]:
        """Which lines say after answering when things were, where the answer does not? Around the same time:
        everything it names."""
        return []

    # --- Editing a card ---

    def editable_texts(self) -> dict[str, str]:
        """Which texts can the user change, by the label of their field in the edit form?
        Order events: the text of each event."""
        return {}

    def with_texts(self, texts: dict[str, str]) -> Self:
        """What is the content with new texts, one for every label of `editable_texts`? Returns a copy.
        Sort into groups: statements move along when their group gets a new name."""
        return self

    def fixed_texts(self) -> dict[str, str]:
        """Which texts does the edit form only show, by their label? Spot the mistake: the passage."""
        return {}

    def problem_after_edit(self, answer: str) -> str:
        """Why can't the user save this content with this answer? "" when it is fine.
        Who am I: a clue contains the answer."""
        return ""

    # --- Asking the question ---

    def first_step(self, card: Card) -> dict:
        """What does the template in templates/questions/ need besides the card, before any answer?
        Who am I: the first clue."""
        return {}


class TypedQuestion(QuestionType):
    """A question the user answers in their own words and rates in the end. The app rates the others."""

    def quotes_for_grading(self, card: Card) -> str:
        """What do the notes say, for the LLM that grades the answer in /quiz/grade?
        Compare across topics: the quotes of both topics."""
        return card.source_quote


# --- Helpers for the fields -----------------------------------------------------------------------


def items_with_quotes[Item: BaseModel](items: list[Item], quotes: list[str]) -> list[Item]:
    """Copies of the items of a content, such as the events, each with its new quote."""
    return [item.model_copy(update={"quote": quote}) for item, quote in zip(items, quotes, strict=True)]


def clean_text(text: str) -> str:
    """Put the text on one line without extra spaces. Quotes can then be joined by line breaks."""
    cleaned = one_line(text)
    if not cleaned:
        raise ValueError("A text can't be empty.")
    return cleaned


CleanText = Annotated[str, AfterValidator(clean_text)]


def require_all_different(texts: list[str], problem: str) -> None:
    if len({simplified_text(text) for text in texts}) < len(texts):
        raise ValueError(problem)


def first_problem(error: ValidationError) -> str:
    """The first thing that is wrong, without pydantic's technical details."""
    message = error.errors()[0]["msg"]
    return message.removeprefix("Value error, ")
