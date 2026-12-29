"""What all prompts that make cards share, and the prompt for multiple-choice and free-text cards.

Every kind of request has a prompt of its own, with its own small schema. The other prompts are with their
question type, in quiz/question_types/.

Every prompt ends with an example, because Ollama uses the schema only to restrict the answer and never
shows it to the model. The examples are real cards that pass our own checks (see tests/test_llm_prompts.py).
"""

import json
from dataclasses import dataclass

from quiz.llm.schemas import TEXT, list_of, object_with, one_of
from quiz.question_types.kinds import Kind

MAX_CARDS_PER_SECTION = 10


@dataclass(frozen=True)
class CardPrompt:
    instructions: str
    example_notes: str
    example_cards: list[dict]
    # What one card looks like, as a JSON schema.
    card_schema: dict
    max_cards: int = 1

    @property
    def system(self) -> str:
        example_answer = json.dumps({"cards": self.example_cards}, ensure_ascii=False)
        return (
            f"{SHARED_RULES}\n{self.instructions}\n"
            f"Example notes:\n{self.example_notes}\n\n"
            f"Example answer:\n{example_answer}\n"
        )

    @property
    def schema(self) -> dict:
        return object_with(cards=list_of(self.card_schema, max_items=self.max_cards))


SHARED_RULES = """\
You make quiz cards that help a reader remember their own notes, for example on a book, an article, a
course or a podcast.

Rules:
- Use only what the notes say. Never add facts from your own knowledge.
- Copy every quote word for word from the notes: a whole sentence, or a part of one.
- Write in the language of the notes.
- Answer in JSON, in the form of the example. The example is about other notes: never copy its texts.
"""

# The tags around the notes also let the mock provider (quiz/llm/mock.py) read them back out.
SECTION_USER_PROMPT = """\
Title: {topic_title}

Notes:
<section>
{section}
</section>

Make the card or cards for these notes."""

# A section often says "he" where the section before it has the name. Only for multiple choice and free text.
SECTION_AFTER_ANOTHER_USER_PROMPT = """\
Title: {topic_title}

The notes just before these, only to know who or what these notes are about. Make no cards about them:
<before>
{before}
</before>

Notes:
<section>
{section}
</section>

Make the card or cards for these notes."""

# --- Multiple choice and free text ----------------------------------------------------------------

GENERATION_PROMPT = CardPrompt(
    instructions="""\
Make a card for every idea in the notes that is worth remembering: usually 6 to 10 cards, each about
something else, and of both kinds:
- "multiple_choice": a question with exactly 4 different "choices". One of them is the "answer", copied
  exactly. The other three are believable but wrong according to the notes.
- "free_text": a question the reader answers in one or two sentences, such as "Why ..." or "How ...". Its
  "choices" is an empty list.

The reader's own answer to a free_text card is compared with yours, and everything that is missing counts
against them. So:
- The "answer" says what the question asks for and nothing more. When a sentence of the notes also tells
  something else, leave that out.
- It really answers the question: a "why" gets the reason, a "how did it change" gets the change. If the
  notes do not say it, ask another question.
- Ask "why" or "what caused" only when the notes themselves give the cause. What something was like, or what
  happened during it, is not its cause: then ask what happened.
- A "why" or "what caused" must have only one sensible answer. When someone who knows the subject could also
  give another reason than the notes do, say in the question what the notes' reason is about, without giving
  it away: not "Why did the bakery do well?" but "What about the bakery's location helped it do well?". When
  that cannot be done, make no card about it.

The reader sees a question weeks later, without the notes. So every question:
- is clear on its own: it names the person or the thing, and never says only "he" or "it". When the notes do
  not say who "he" is, make no card about it;
- asks one thing, not two;
- does not already hold its answer.

Ask about ideas, arguments, causes and consequences, not about small details. "source_quote" is the passage
of the notes that has the answer.

Go through the notes from the first sentence to the last, so that no part is left out. Make fewer cards
when the notes are short. If they have nothing worth remembering, answer {"cards": []}.
""",
    example_notes=(
        "Plato distrusted democracy. He compared the state to a ship: nobody would let the passengers vote "
        "on how to steer it, because steering takes knowledge."
    ),
    example_cards=[
        {
            "kind": Kind.FREE_TEXT,
            "question": "Why did Plato compare the state to a ship?",
            "answer": (
                "Steering a ship takes knowledge, so nobody would put it to a vote. He thought the same of "
                "ruling a state."
            ),
            "choices": [],
            "source_quote": (
                "nobody would let the passengers vote on how to steer it, because steering takes knowledge"
            ),
        },
        {
            "kind": Kind.MULTIPLE_CHOICE,
            "question": "What did Plato think of democracy?",
            "answer": "He distrusted it",
            "choices": [
                "He saw it as the best form of rule",
                "He distrusted it",
                "He wanted it only in times of war",
                "He had no opinion on it",
            ],
            "source_quote": "Plato distrusted democracy.",
        },
    ],
    card_schema=object_with(
        kind=one_of([Kind.MULTIPLE_CHOICE, Kind.FREE_TEXT]),
        question=TEXT,
        answer=TEXT,
        choices=list_of(TEXT, max_items=4),
        source_quote=TEXT,
    ),
    max_cards=MAX_CARDS_PER_SECTION,
)
