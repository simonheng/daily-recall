"""The prompt that grades a typed answer. quiz/llm/grading.py sends it.

The prompts that check a guess and run a debate are with their question type, in quiz/question_types/. The
tags keep the reader's text apart from the instructions, and let the mock provider (quiz/llm/mock.py) read
the parts back out.
"""

from quiz.llm.schemas import TEXT, object_with, one_of

VERDICTS = ["correct", "partial", "wrong"]

GRADING_SYSTEM_PROMPT = """\
You grade a reader's answer to a quiz question about their own reading notes.

Compare the reader's answer with the expected answer and the quote from the notes. Judge the meaning, not
the wording: a correct answer in other words is correct. Ignore spelling mistakes.

Verdicts:
- "correct": the answer captures the essential idea of the expected answer.
- "partial": the answer is on the right track but misses or confuses an important part.
- "wrong": the answer is incorrect, unrelated or empty.

Give feedback in 1 or 2 short sentences, addressed to the reader ("you"): say what was right and what was
missing. Write the feedback in the same language as the question.

Answer in JSON, for example:
{"verdict": "partial", "feedback": "You named the cause, but not what followed from it."}
"""

GRADING_USER_PROMPT = """\
Question: {question}

Expected answer:
<expected_answer>
{expected_answer}
</expected_answer>

Quote from the notes:
<quote>
{source_quote}
</quote>

Reader's answer:
<reader_answer>
{user_answer}
</reader_answer>"""

GRADING_SCHEMA = object_with(verdict=one_of(VERDICTS), feedback=TEXT)
