"""Defend a view: the user makes a case, the LLM objects, the user replies, and the LLM judges the debate.

The notes the LLM gets are about one section: a local model can only take in a few pages at once.
"""

from dataclasses import dataclass

from quiz.llm.answer_prompts import GRADING_SCHEMA
from quiz.llm.base import LLMError, LLMProvider
from quiz.llm.card_prompts import CardPrompt
from quiz.llm.grading import Grade, grade_from_response
from quiz.llm.puzzle_checks import PuzzleCheckPrompt
from quiz.llm.schemas import TEXT, YES_OR_NO, list_of, object_with
from quiz.models import Card
from quiz.notes.chunking import split_into_sections
from quiz.notes.texts import quote_is_in_section
from quiz.question_types.base import TypedQuestion
from quiz.question_types.kinds import Kind

REQUEST_FOR_AN_ARGUMENT = "You have not made a case yet. Which point in your notes supports this view best?"

DEFEND_VIEW_PROMPT = CardPrompt(
    instructions="""\
Make one card with a view that the reader has to defend.

A view is an opinion. The notes give reasons for it, but a reasonable person could disagree. A fact that the
notes simply state is not a view. If the notes do not give reasons for a view, answer {"cards": []}.
- "reasons": the reasons that the notes give for the view, each in a few words.
- "question": the view, as one short statement and not as a question. Use plain, everyday words, as if you say
  it to a friend. The reader sees only this sentence, so it must be clear without the notes: name who or what
  it is about. Never claim more than the notes do: what "may" be so in the notes is not certain.
- "answer": the best case for the view that can be made with the notes, in 1 to 3 short sentences.
- "source_quote": the passage of the notes that supports the view best.
""",
    example_notes=(
        "Athens is called the first democracy. But women, slaves and foreigners could not vote, and rich "
        "families held most of the high offices."
    ),
    example_cards=[
        {
            "reasons": ["most people could not vote", "rich families held most offices"],
            "question": "Athens was not a real democracy.",
            "answer": (
                "Women, slaves and foreigners could not vote, and rich families held most high offices. So "
                "only a part of the people had a say."
            ),
            "source_quote": "women, slaves and foreigners could not vote",
        }
    ],
    # "reasons" is never stored: writing them first makes the model think about whether it is a view at all.
    card_schema=object_with(
        reasons=list_of(TEXT, max_items=3), question=TEXT, answer=TEXT, source_quote=TEXT
    ),
)

DEFEND_VIEW_CHECK = PuzzleCheckPrompt(
    instructions="""\
The puzzle is a view. The reader sees only that one sentence, days after reading, and has to defend it.
- "means": what the view says, in other, simpler words.
- "clear_alone": true only if the sentence itself names who or what it is about. With only "he", "this" or
  "the king" the reader cannot know who is meant, so then it is false.
- "plain_words": true only if the sentence is correct and uses everyday words. Stiff or formal words that you
  would not say to a friend make it false.
- "against": what the notes say against the view, or that makes it doubtful. Otherwise "nothing".
- "supported": true only if the notes give more reasons for the view than against it. Something that "may" be
  so in the notes does not support a view that is certain of it.
- "can_disagree": true only if it is a judgment, such as what mattered most, what was good or bad, or what
  something really was. It is false for a fact, such as what someone did, had or built.
- "reason": one short sentence.
- "good": true only if "clear_alone", "plain_words", "supported" and "can_disagree" are all true.""",
    schema=object_with(
        means=TEXT,
        clear_alone=YES_OR_NO,
        plain_words=YES_OR_NO,
        against=TEXT,
        supported=YES_OR_NO,
        can_disagree=YES_OR_NO,
        reason=TEXT,
        good=YES_OR_NO,
    ),
)


OBJECTION_SYSTEM_PROMPT = """\
You are a friendly but critical debate partner. A reader defends a view with their own reading notes. You
raise one objection, and the reader will reply to it.

Rules:
- Write one short sentence with something from the notes that seems to go against the reader's argument. Then
  ask one short question about it. Address the reader as "you".
- Use plain, everyday words. The reader must understand the objection at once, without the notes.
- Use only the notes and the reader's argument. Never bring in other facts, names, dates or examples.
- Do not say whether the reader is right, and do not make the reader's case for them.
- Write in the language of the view.

Answer in JSON, for example:
{"objection": "Your notes say nobody obeyed the late reform. Why would its timing matter then?"}
"""

OBJECTION_USER_PROMPT = """\
The view:
<view>
{view}
</view>

The reader's notes:
<notes>
{notes}
</notes>

The reader's argument:
<argument>
{argument}
</argument>"""

OBJECTION_SCHEMA = object_with(objection=TEXT)

DEBATE_VERDICT_SYSTEM_PROMPT = """\
You judge how well a reader defended a view with their own reading notes. The reader made an argument, got
an objection, and replied to it.

Look at the argument and the reply together. Judge the meaning, not the wording, and ignore spelling
mistakes. The expected argument is one good defence: another one that the notes support is just as good. The
objection only tests the reader. It is not a fact, and the reader may reject it or partly agree with it.

Verdicts:
- "correct": the reader supports the view with points from the notes and gives a sensible reply to the
  objection.
- "partial": the reader has a good point, but leaves out something important or does not deal with the
  objection.
- "wrong": the reader does not support the view, or says things that go against the notes.

Give feedback in 1 or 2 short sentences, addressed to the reader ("you"): name the strongest point and what
was missing. Use only the notes. Write in the language of the view.

Answer in JSON, for example:
{"verdict": "partial", "feedback": "Your point about the cost is strong, but the objection still stands."}
"""

DEBATE_VERDICT_USER_PROMPT = """\
The view:
<view>
{view}
</view>

The reader's notes:
<notes>
{notes}
</notes>

Expected argument:
<expected_argument>
{expected_argument}
</expected_argument>

The reader's argument:
<argument>
{argument}
</argument>

The objection:
<objection>
{objection}
</objection>

The reader's reply:
<reply>
{reply}
</reply>"""


class DefendView(TypedQuestion):
    kind = Kind.DEFEND_VIEW
    label = "Defend a view"
    special_prompt = DEFEND_VIEW_PROMPT
    puzzle_check = DEFEND_VIEW_CHECK
    is_long = True

    def puzzle_text(self, answer: str) -> str:
        return f"Expected defence: {answer}"

    def first_step(self, card: Card) -> dict:
        return argument_step()


# --- What the page shows --------------------------------------------------------------------------


def argument_step(notice: str = "") -> dict:
    """Round one: the user makes their case."""
    return {"round": 1, "notice": notice}


def reply_step(argument: str, objection: str, notice: str = "") -> dict:
    """Round two: the user answers the objection."""
    return {"round": 2, "argument": argument, "objection": objection, "notice": notice}


@dataclass
class Debate:
    """What was said so far. Later parts are empty when the debate ended early."""

    argument: str
    objection: str = ""
    reply: str = ""

    def as_text(self) -> str:
        """The whole debate as one text, to save with the review."""
        parts = [("My case", self.argument), ("Objection", self.objection), ("My reply", self.reply)]
        return "\n\n".join(f"{speaker}: {said.strip()}" for speaker, said in parts if said.strip())


# --- What the LLM does ----------------------------------------------------------------------------


def notes_for_debate(card: Card) -> str:
    """The section of the notes the view comes from. One quote alone gives the LLM little to build on."""
    for section in split_into_sections(card.source.text):
        if quote_is_in_section(card.source_quote, section):
            return section
    return card.source_quote


def raise_objection(provider: LLMProvider, view: str, notes: str, argument: str) -> str:
    """The LLM's objection to the reader's argument, a sentence and a question. Raises LLMError on failure."""
    if not argument.strip():
        return REQUEST_FOR_AN_ARGUMENT

    user_prompt = OBJECTION_USER_PROMPT.format(view=view, notes=notes, argument=argument)
    response = provider.complete_json(OBJECTION_SYSTEM_PROMPT, user_prompt, OBJECTION_SCHEMA)
    objection = response.get("objection")
    if not isinstance(objection, str) or not objection.strip():
        raise LLMError("The model did not come up with an objection.")
    return objection.strip()


def judge_debate(
    provider: LLMProvider,
    view: str,
    notes: str,
    expected_argument: str,
    argument: str,
    objection: str,
    reply: str,
) -> Grade:
    """The verdict on the reader's argument and reply together. Raises LLMError on failure."""
    if not argument.strip():
        return Grade(verdict="wrong", feedback="You did not make a case for this view.")
    if not reply.strip():
        return Grade(verdict="wrong", feedback="You did not reply to the objection.")

    user_prompt = DEBATE_VERDICT_USER_PROMPT.format(
        view=view,
        notes=notes,
        expected_argument=expected_argument,
        argument=argument,
        objection=objection,
        reply=reply,
    )
    response = provider.complete_json(DEBATE_VERDICT_SYSTEM_PROMPT, user_prompt, GRADING_SCHEMA)
    return grade_from_response(response)
