"""LLM provider for Claude through the Anthropic API."""

import anthropic

from quiz.llm.base import LLMError, parse_json_object

# The most the model may write, its thinking included. Above 21,333 the package only allows streaming.
MAX_OUTPUT_TOKENS = 16_000


class AnthropicProvider:
    def __init__(self, api_key: str, model: str, client: anthropic.Anthropic | None = None):
        if client is None and not api_key:
            raise LLMError(
                "The key for Claude is not set. Add it to the settings of the app as ANTHROPIC_API_KEY, "
                "then restart the app."
            )
        self.api_key = api_key
        self.model = model
        self.client = client or anthropic.Anthropic(api_key=api_key)

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        # Claude refuses some JSON-schema keywords, such as maxItems, which Ollama does use.
        answer_form = {"type": "json_schema", "schema": anthropic.transform_schema(schema)}
        try:
            message = self.client.messages.create(
                model=self.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"format": answer_form},
            )
        except anthropic.AuthenticationError as error:
            raise LLMError(
                "Claude did not accept the API key. Check the setting ANTHROPIC_API_KEY."
            ) from error
        except anthropic.NotFoundError as error:
            raise LLMError(
                f"Claude does not know the model {self.model}. "
                "Check the setting ANTHROPIC_MODEL or CARDS_MODEL."
            ) from error
        except anthropic.APIConnectionError as error:
            raise LLMError("Could not reach the Claude API. Is this computer online?") from error
        except anthropic.AnthropicError as error:
            # "from None", because a traceback would show the original message, which may hold the key.
            raise LLMError(f"The Claude API call failed: {self._without_api_key(str(error))}") from None

        return parse_json_object(_answer_text(message))

    def _without_api_key(self, message: str) -> str:
        if not self.api_key:
            return message
        return message.replace(self.api_key, "[API key]")


def _answer_text(message: anthropic.types.Message) -> str:
    """The text of a finished answer, without the thinking that may come before it."""
    if message.stop_reason == "refusal":
        raise LLMError("Claude refused to answer this request.")
    if message.stop_reason == "max_tokens":
        raise LLMError("Claude's answer was too long, so it was cut off.")
    if message.stop_reason != "end_turn":
        raise LLMError(f"Claude did not finish its answer ({message.stop_reason}).")
    return "".join(block.text for block in message.content if block.type == "text")
