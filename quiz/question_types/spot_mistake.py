"""Spot the mistake: a passage from the notes with one phrase changed. The user taps the wrong word."""

import re
import string
from dataclasses import dataclass

from pydantic import model_validator

from quiz.llm.card_prompts import CardPrompt
from quiz.llm.schemas import TEXT, object_with
from quiz.models import Card
from quiz.notes.texts import contains_words
from quiz.question_types.base import CleanText, QuestionType, require_all_different
from quiz.question_types.kinds import Kind

MAX_PASSAGE_WORDS = 60
PUNCTUATION = string.punctuation + "“”‘’„«»…–—"

SPOT_MISTAKE_PROMPT = CardPrompt(
    instructions="""\
Make one card in which the reader finds a mistake. You pick a passage and one phrase in it. The app replaces
that phrase with a wrong one.
- "passage": 1 to 3 sentences, copied word for word from the notes, at most 60 words. Do not put the mistake
  in it.
- "original_phrase": 1 to 4 words, copied exactly from the passage, that matter for its meaning: a name, a
  place, a number or a key idea. The phrase occurs only once in the passage.
- "wrong_phrase": what the app puts in its place. It is of the same sort and fits the grammar of the
  sentence, but it is clearly wrong according to the notes.

If no sentence of the notes has a fact or idea worth checking, answer {"cards": []}.
""",
    example_notes=(
        "Solon cancelled the debts of the poor and ended debt slavery. Many Athenians wanted him to rule "
        "as a tyrant, but he refused."
    ),
    example_cards=[
        {
            "content": {
                "passage": "Solon cancelled the debts of the poor and ended debt slavery.",
                "original_phrase": "the poor",
                "wrong_phrase": "the rich",
            }
        }
    ],
    card_schema=object_with(
        content=object_with(passage=TEXT, original_phrase=TEXT, wrong_phrase=TEXT),
    ),
)


@dataclass
class PassageWord:
    """One word of the passage the user sees, with the punctuation attached to it."""

    text: str
    is_wrong: bool


class SpotMistake(QuestionType):
    kind = Kind.SPOT_MISTAKE
    label = "Spot the mistake"
    standard_question = "One thing in this passage from your notes was changed. What is wrong?"
    special_prompt = SPOT_MISTAKE_PROMPT

    # As in the notes, so with the original phrase.
    passage: CleanText
    original_phrase: CleanText
    wrong_phrase: CleanText

    @model_validator(mode="after")
    def check_passage_and_phrases(self) -> "SpotMistake":
        if len(self.passage.split()) > MAX_PASSAGE_WORDS:
            raise ValueError(f"The passage can have at most {MAX_PASSAGE_WORDS} words.")
        if len(phrase_positions(self.original_phrase, self.passage)) != 1:
            raise ValueError("The right phrase must occur exactly once in the passage.")
        require_all_different(
            [self.original_phrase, self.wrong_phrase], "The wrong phrase must differ from the right phrase."
        )
        return self

    def quotes(self) -> list[str]:
        return [self.passage]

    def solution(self) -> str:
        return f"“{self.wrong_phrase}” should be “{self.original_phrase}”"

    def problem_in_new_card(self, answer: str, section: str, other_section: str) -> str:
        # Not only a quote: any other difference from the notes would be a second mistake.
        if not contains_words(section, self.passage):
            return "the passage is not word for word in the notes"
        return ""

    def editable_texts(self) -> dict[str, str]:
        return {"Right phrase": self.original_phrase, "Wrong phrase": self.wrong_phrase}

    def with_texts(self, texts: dict[str, str]) -> "SpotMistake":
        return SpotMistake(
            passage=self.passage, original_phrase=texts["Right phrase"], wrong_phrase=texts["Wrong phrase"]
        )

    def fixed_texts(self) -> dict[str, str]:
        # The passage is a quote, so it can't be edited, but it is needed to choose the right phrase.
        return {"Passage": self.passage}

    def first_step(self, card: Card) -> dict:
        return self.step()

    def step(self, first_tap: int | None = None) -> dict:
        """What the page shows. `first_tap` is the index of the word tapped wrongly on the first try."""
        words = [word.text for word in self.passage_words()]
        return {
            "words": words,
            "first_tap": first_tap,
            "first_tapped_word": without_punctuation(words[first_tap]) if first_tap is not None else "",
        }

    def passage_words(self) -> list[PassageWord]:
        """The words of the passage with the wrong phrase in place. Any word it touches is wrong."""
        text_before, _, text_after = self.passage_parts()
        wrong_start = len(text_before)
        wrong_end = wrong_start + len(self.wrong_phrase)
        passage_with_mistake = text_before + self.wrong_phrase + text_after

        return [
            PassageWord(text=word.group(), is_wrong=word.start() < wrong_end and word.end() > wrong_start)
            for word in re.finditer(r"\S+", passage_with_mistake)
        ]

    def passage_parts(self) -> tuple[str, str, str]:
        """The passage as in the notes: the text before the right phrase, the phrase, and the rest."""
        # The content's own checks guarantee that the original phrase occurs exactly once.
        start = phrase_positions(self.original_phrase, self.passage)[0]
        end = start + len(self.original_phrase)
        return self.passage[:start], self.original_phrase, self.passage[end:]


def phrase_positions(phrase: str, passage: str) -> list[int]:
    """Where the phrase starts in the passage, counting whole words only ("art" is not in "party")."""
    whole_phrase = rf"(?<!\w){re.escape(phrase)}(?!\w)"
    return [match.start() for match in re.finditer(whole_phrase, passage)]


def without_punctuation(word: str) -> str:
    """The word without the punctuation around it, to name it in a sentence. A lone dash stays a dash."""
    return word.strip(PUNCTUATION) or word
