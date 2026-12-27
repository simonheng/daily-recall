"""A provider for tests: returns prepared responses in order and remembers what it was asked."""

from dataclasses import dataclass

from quiz.llm.base import LLMError


@dataclass
class FakeCall:
    system: str
    user: str
    schema: dict


class FakeProvider:
    def __init__(self, responses: list[dict | Exception] | None = None):
        # A queued exception is raised instead of returned, to simulate a failing LLM.
        self.responses = list(responses or [])
        self.calls: list[FakeCall] = []

    def queue(self, response: dict | Exception) -> None:
        self.responses.append(response)

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        self.calls.append(FakeCall(system=system, user=user, schema=schema))
        if not self.responses:
            raise LLMError("FakeProvider has no responses left.")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response
