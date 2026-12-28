"""LLM provider for Claude through the Anthropic API."""

import anthropic

from quiz.llm.base import LLMError

# The model must call this tool; its input is the JSON answer. Claude Haiku can be forced to call a tool, but
# some other models refuse such requests (Opus and Sonnet 5.5 and 5.6, for example).
ANSWER_TOOL_NAME = "give_answer"
MAX_OUTPUT_TOKENS = 4096


class AnthropicProvider:
    def __init__(self, api_key: str, model: str, client: anthropic.Anthropic | None = None):
        if client is None and not api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set.")
        self.model = model
        self.client = client or anthropic.Anthropic(api_key=api_key)

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        answer_tool = {
            "name": ANSWER_TOOL_NAME,
            "description": "Give your answer in this structured form.",
            "input_schema": schema,
        }
        try:
            message = self.client.messages.create(
                model=self.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user}],
                tools=[answer_tool],
                tool_choice={"type": "tool", "name": ANSWER_TOOL_NAME},
            )
        except anthropic.AuthenticationError as error:
            raise LLMError(
                "Claude did not accept the API key. Check the setting ANTHROPIC_API_KEY."
            ) from error
        except anthropic.NotFoundError as error:
            raise LLMError(
                f"Claude does not know the model {self.model}. Check the setting ANTHROPIC_MODEL."
            ) from error
        except anthropic.APIConnectionError as error:
            raise LLMError("Could not reach the Claude API. Is this computer online?") from error
        except anthropic.AnthropicError as error:
            raise LLMError(f"The Claude API call failed: {error}") from error

        for block in message.content:
            if block.type == "tool_use" and block.name == ANSWER_TOOL_NAME:
                return dict(block.input)
        raise LLMError("Claude did not return a structured answer.")
