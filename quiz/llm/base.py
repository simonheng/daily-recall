"""The interface every LLM provider implements, and what the providers share."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


class LLMError(Exception):
    """The LLM could not be reached or gave an unusable answer. The message is fit to show the user."""


class LLMProvider(Protocol):
    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        """Send a system and user prompt and return the model's answer as a dict matching `schema`."""
        ...


# The most searches of one request. Every search costs money.
MAX_SEARCHES = 3


@dataclass(frozen=True)
class SearchedAnswer:
    answer: dict
    page_titles: dict[str, str]  # By address: every page that the searches of this answer found.


class WebSearcher(Protocol):
    """What only some providers can do. Settings.can_search_the_web() says whether the card maker is one."""

    def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
        """Like LLMProvider.complete_json, but the model searches the internet before it answers."""
        ...


# Gets the tokens read and written by one request. Never raises.
TokenCounter = Callable[[int, int], None]


def ignore_tokens(read: int, written: int) -> None:
    """The counter of a provider whose tokens nobody counts."""


def token_number(value: object) -> int:
    """A number of tokens as a provider gave it. 0 for what it left out or is no whole number."""
    # type() and not isinstance(), because True is an int too.
    return value if type(value) is int and value > 0 else 0


def parse_json_object(text: str) -> dict:
    """The JSON object a model wrote as its answer. Raises LLMError when it is anything else."""
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise LLMError("The model's answer was not valid JSON.") from error
    if not isinstance(parsed, dict):
        raise LLMError("The model's answer was not a JSON object.")
    return parsed
