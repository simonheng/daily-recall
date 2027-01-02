"""A provider for tests: returns prepared responses in order and remembers what it was asked."""

from collections.abc import Callable
from dataclasses import dataclass

from quiz.llm.base import LLMError, SearchedAnswer


@dataclass
class FakeCall:
    system: str
    user: str
    schema: dict
    searched: bool = False  # Whether it was asked with search_and_complete_json.


class FakeProvider:
    def __init__(
        self,
        responses: list[dict | SearchedAnswer | Exception] | None = None,
        before_answer: Callable[[FakeCall], None] | None = None,
    ):
        # A queued exception is raised instead of returned, to simulate a failing LLM.
        self.responses = list(responses or [])
        # For what happens while the LLM works on a request.
        self.before_answer = before_answer
        self.calls: list[FakeCall] = []

    def queue(self, response: dict | SearchedAnswer | Exception) -> None:
        self.responses.append(response)

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        return self._answer(FakeCall(system=system, user=user, schema=schema))

    def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
        return self._answer(FakeCall(system=system, user=user, schema=schema, searched=True))

    def _answer(self, call: FakeCall) -> dict | SearchedAnswer:
        self.calls.append(call)
        if self.before_answer:
            self.before_answer(call)
        if not self.responses:
            raise LLMError("FakeProvider has no responses left.")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response
