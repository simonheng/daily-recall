"""Who or what am I: the user guesses a person, people, place or idea from clues, from hard to easy."""

from pydantic import BaseModel, Field, model_validator

from quiz.llm.base import LLMError, LLMProvider
from quiz.llm.card_prompts import CardPrompt
from quiz.llm.schemas import TEXT, YES_OR_NO, list_of, object_with
from quiz.models import Card, Rating
from quiz.notes.texts import contains_words, simplified_text
from quiz.question_types.base import CleanText, TypedQuestion, require_all_different
from quiz.question_types.kinds import Kind

WHO_AM_I_PROMPT = CardPrompt(
    instructions="""\
Make one "Who or what am I?" card. The reader guesses a person, people, place or idea from clues.
- "answer": the name of the person, people, place or idea.
- "clues": 3 or 4 clues, from hard to easy. The first clue fits several answers, the last one nearly gives
  it away. Each clue has:
  - "text": one short sentence that starts with "I" or "My". It never contains the answer or a part of its
    name.
  - "quote": the sentence of the notes that says so. This one may contain the answer. Two clues may use the
    same sentence.

If the notes do not tell at least 3 things about one person, people, place or idea, answer {"cards": []}.
""",
    example_notes=(
        "Socrates wrote nothing himself. He questioned people until they saw how little they knew. In 399 "
        "BC he was sentenced to death for corrupting the young."
    ),
    example_cards=[
        {
            "answer": "Socrates",
            "content": {
                "clues": [
                    {
                        "text": "I left no writings of my own.",
                        "quote": "Socrates wrote nothing himself.",
                    },
                    {
                        "text": "I asked questions that showed people how little they knew.",
                        "quote": "He questioned people until they saw how little they knew.",
                    },
                    {
                        "text": "I was sentenced to death for corrupting the young.",
                        "quote": "In 399 BC he was sentenced to death for corrupting the young.",
                    },
                ]
            },
        }
    ],
    card_schema=object_with(
        answer=TEXT,
        content=object_with(clues=list_of(object_with(text=TEXT, quote=TEXT), max_items=4)),
    ),
)


GUESS_SYSTEM_PROMPT = """\
You check a guess in a "Who or what am I?" quiz about a reader's own notes.

Does the guess mean the same person, people, place or idea as the right answer?

- The same: a spelling mistake, another spelling or language, or a shorter or longer name. For example
  "Ceasar" for "Julius Caesar", or "Stoics" for "Stoicism".
- The same: a description that fits only the right answer. For example "the teacher of Plato" for "Socrates".
- Not the same: someone or something else, even if it is closely related. For example "Plato" for "Socrates".
- Not the same: a guess that is too broad. For example "a philosopher" for "Socrates".

Answer in JSON: {"same": true} or {"same": false}
"""

GUESS_USER_PROMPT = """\
Right answer:
<right_answer>
{answer}
</right_answer>

Guess:
<guess>
{guess}
</guess>"""

GUESS_SCHEMA = object_with(same=YES_OR_NO)


class Clue(BaseModel):
    text: CleanText
    # Often names the answer, so it is only shown when the card is finished.
    quote: CleanText


class WhoAmI(TypedQuestion):
    kind = Kind.WHO_AM_I
    label = "Who or what am I?"
    standard_question = "Who or what am I?"
    special_prompt = WHO_AM_I_PROMPT
    # The answer can be what the topic is about.
    hides_topic_title = True

    # From hard to easy. The person or thing they describe is the card's answer.
    clues: list[Clue] = Field(min_length=3, max_length=4)

    @model_validator(mode="after")
    def check_clues_differ(self) -> "WhoAmI":
        require_all_different([clue.text for clue in self.clues], "The clues must all be different.")
        return self

    def quotes(self) -> list[str]:
        return [clue.quote for clue in self.clues]

    def with_quotes(self, quotes: list[str]) -> "WhoAmI":
        clues = [Clue(text=clue.text, quote=quote) for clue, quote in zip(self.clues, quotes, strict=True)]
        return WhoAmI(clues=clues)

    def problem_in_new_card(self, answer: str, section: str, other_section: str) -> str:
        return "a clue contains the answer" if self.reveals_answer(answer) else ""

    def editable_texts(self) -> dict[str, str]:
        return {f"Clue {number}": clue.text for number, clue in enumerate(self.clues, start=1)}

    def with_texts(self, texts: dict[str, str]) -> "WhoAmI":
        clues = [
            Clue(text=texts[f"Clue {number}"], quote=clue.quote)
            for number, clue in enumerate(self.clues, start=1)
        ]
        return WhoAmI(clues=clues)

    def problem_after_edit(self, answer: str) -> str:
        if self.reveals_answer(answer):
            return "A clue gives the answer away. Clues can't contain the answer."
        return ""

    def reveals_answer(self, answer: str) -> bool:
        """True if a clue contains the answer as whole words, ignoring case, accents and punctuation.

        The quotes of the clues may contain it.
        """
        return any(contains_words(clue.text, answer) for clue in self.clues)

    def first_step(self, card: Card) -> dict:
        return self.step(clues_shown=1)

    def step(self, clues_shown: int, wrong_guess: str = "", notice: str = "") -> dict:
        """The first `clues_shown` clues. Only their texts: the quotes often name the answer."""
        return {
            "clues": [clue.text for clue in self.clues[:clues_shown]],
            "clue_count": len(self.clues),
            "wrong_guess": wrong_guess,
            "notice": notice,
        }

    def clue_rating(self, clues_shown: int) -> int:
        """The rating for a right guess after this many clues. Not guessing it at all is Rating.AGAIN."""
        clue_count = len(self.clues)
        if not 1 <= clues_shown <= clue_count:
            raise ValueError(f"The number of clues shown must be from 1 to {clue_count}, not {clues_shown}.")

        if clues_shown == 1:
            return Rating.EASY
        if clues_shown == clue_count:
            return Rating.HARD
        return Rating.GOOD


def is_right_guess(provider: LLMProvider, answer: str, guess: str) -> bool:
    """True if the guess means the same person or thing as the answer. Raises LLMError on failure.

    The LLM is only asked when the guess is not simply the answer itself.
    """
    simplified_guess = simplified_text(guess)
    if not simplified_guess:
        return False
    if simplified_guess == simplified_text(answer):
        return True

    user_prompt = GUESS_USER_PROMPT.format(answer=answer, guess=guess)
    response = provider.complete_json(GUESS_SYSTEM_PROMPT, user_prompt, GUESS_SCHEMA)
    is_same = response.get("same")
    if not isinstance(is_same, bool):
        raise LLMError("The model did not say whether the guess is right.")
    return is_same
