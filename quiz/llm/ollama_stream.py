"""Reads the answer of Ollama while the model is writing it.

Ollama sends one JSON object per line: a piece of the answer, and in the last one why it ended.
"""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass

from quiz.llm.base import LLMError, token_number

# Some models write a complete answer and then only blank characters without end, so that the JSON is never
# closed. Neatly indented JSON has a few dozen of them in a row at most, so this many mean nothing more comes.
ENDLESS_BLANKS = 200

# A whole string, so that the brackets in it are not taken for brackets of the JSON.
JSON_STRING = re.compile(r'"(?:\\.|[^"\\])*"')
CLOSING_BRACKETS = {"{": "}", "[": "]"}


@dataclass
class StreamedAnswer:
    text: str
    # We stopped reading, because nothing but blanks came any more.
    ran_into_blanks: bool = False
    # Ollama stopped writing, because the answer reached the most it may write.
    was_cut_off: bool = False
    # Only the last line has them, and Ollama can leave out what was read when the prompt was cached.
    tokens_read: int = 0
    tokens_written: int = 0


def read_answer(lines: Iterable[str]) -> StreamedAnswer:
    """Put the pieces of the answer together, up to its end or to where only blanks follow.

    Raises LLMError when the answer can't be read or ends before it is finished.
    """
    text = ""
    for line in lines:
        reply = parse_reply(line)
        text += _piece_of_answer(reply)
        if _ends_in_endless_blanks(text):
            return StreamedAnswer(text, ran_into_blanks=True)
        if reply.get("done") is True:
            return StreamedAnswer(
                text,
                was_cut_off=reply.get("done_reason") == "length",
                tokens_read=token_number(reply.get("prompt_eval_count")),
                tokens_written=token_number(reply.get("eval_count")),
            )
    raise LLMError("Ollama's answer broke off.")


def parse_reply(text: str) -> dict:
    """One JSON object as Ollama sends it: a whole response, or one line of a streamed one."""
    try:
        reply = json.loads(text)
    except ValueError as error:
        raise LLMError("Ollama returned a response that is not JSON.") from error
    if not isinstance(reply, dict):
        raise LLMError("Ollama returned a response in an unknown form.")
    return reply


def with_missing_brackets(text: str) -> str:
    """The JSON with the closing brackets it lacks at the end. Nothing else is repaired."""
    still_open = []
    for bracket in re.findall(r"[{}\[\]]", JSON_STRING.sub("", text)):
        if bracket in CLOSING_BRACKETS:
            still_open.append(bracket)
        elif still_open:
            still_open.pop()
    return text + "".join(CLOSING_BRACKETS[bracket] for bracket in reversed(still_open))


def _piece_of_answer(reply: dict) -> str:
    if "error" in reply:
        raise LLMError(f"Ollama returned an error: {str(reply['error'])[:200]}")
    message = reply.get("message")
    piece = message.get("content") if isinstance(message, dict) else None
    if not isinstance(piece, str):
        raise LLMError("Ollama's answer has no text from the model.")
    return piece


def _ends_in_endless_blanks(text: str) -> bool:
    end = text[-ENDLESS_BLANKS:]
    return len(end) == ENDLESS_BLANKS and end.isspace()
