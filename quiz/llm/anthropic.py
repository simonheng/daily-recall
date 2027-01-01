"""LLM provider for Claude through the Anthropic API."""

import anthropic
import httpx2

from quiz.llm.base import (
    MAX_SEARCHES,
    LLMError,
    SearchedAnswer,
    TokenCounter,
    ignore_tokens,
    parse_json_object,
    token_number,
)

# The most the model may write, its thinking included. Above 21,333 the package only allows streaming.
MAX_OUTPUT_TOKENS = 16_000
CONNECT_TIMEOUT_SECONDS = 5.0
# The answer comes in one piece, after all the thinking.
ANSWER_TIMEOUT_SECONDS = 300.0
# A search can take minutes, and one that is broken off can have cost money, so it keeps the package's 10
# minutes.
SEARCH_TIMEOUT = anthropic.DEFAULT_TIMEOUT

# Claude counts the searches over all parts of a paused answer.
WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": MAX_SEARCHES}
# How often a long search that Claude paused may go on.
MAX_CONTINUATIONS = 3

# All that the model took in. "input_tokens" leaves out what came from a cache or went into one.
READ_TOKEN_FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")

# The errors of the package's HTTP client with which a request never got to Claude.
NEVER_CONNECTED = (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout, httpx2.ProxyError)
SEARCH_BROKE_OFF_MESSAGE = (
    "The connection to Claude broke off during the search. It may still have cost money."
)

NO_PAGES_MESSAGE = "The search on the internet found no pages. Try again later."
# What Claude's refusal says when the account does not allow searching.
SEARCH_IS_OFF = "web search is not enabled"
SEARCH_IS_OFF_MESSAGE = (
    "Web search is switched off for your Claude account. Switch it on in the Claude Console, under "
    "Capabilities."
)


class AnthropicProvider:
    def __init__(
        self,
        api_key: str,
        model: str,
        client: anthropic.Anthropic | None = None,
        count_tokens: TokenCounter = ignore_tokens,
    ):
        self.api_key = api_key
        self.model = model
        timeout = httpx2.Timeout(ANSWER_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS)
        self.client = client or anthropic.Anthropic(api_key=api_key, timeout=timeout)
        self.count_tokens = count_tokens

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        message = self._ask(self.client, [{"role": "user", "content": user}], system, schema)
        _refuse_unfinished_answer(message)
        return parse_json_object("".join(_texts(message.content)))

    def search_and_complete_json(self, system: str, user: str, schema: dict) -> SearchedAnswer:
        # The package would try twice more, but a request that broke off can have cost money.
        client = self.client.with_options(max_retries=0, timeout=SEARCH_TIMEOUT)
        messages = [{"role": "user", "content": user}]
        blocks = []
        for _ in range(1 + MAX_CONTINUATIONS):
            try:
                message = self._ask(client, messages, system, schema, tools=[WEB_SEARCH_TOOL])
            except LLMError as problem:
                if _broke_off(problem.__cause__, is_continuation=len(messages) > 1):
                    raise LLMError(SEARCH_BROKE_OFF_MESSAGE) from problem
                raise
            blocks += message.content
            if message.stop_reason != "pause_turn":
                break
            # Sent back unchanged, Claude goes on where it stopped.
            messages = [*messages, {"role": "assistant", "content": message.content}]
        _refuse_unfinished_answer(message)

        page_titles = _page_titles(blocks)
        if not page_titles:
            raise LLMError(NO_PAGES_MESSAGE)
        # Claude also writes before and between its searches, so only a text after the last one is the answer.
        texts = _texts(_after_last_search(blocks))
        return SearchedAnswer(parse_json_object(texts[-1] if texts else ""), page_titles)

    def _ask(
        self,
        client: anthropic.Anthropic,
        messages: list[dict],
        system: str,
        schema: dict,
        **options: object,
    ) -> anthropic.types.Message:
        # Claude refuses some JSON-schema keywords, such as maxItems, which Ollama does use.
        answer_form = {"type": "json_schema", "schema": anthropic.transform_schema(schema)}
        try:
            message = client.messages.create(
                model=self.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=system,
                messages=messages,
                output_config={"format": answer_form},
                **options,
            )
        except anthropic.AuthenticationError as error:
            raise LLMError(
                "Claude did not accept the API key. Check the setting ANTHROPIC_API_KEY."
            ) from error
        except anthropic.NotFoundError as error:
            raise LLMError(
                f"Claude does not know the model {self.model}. "
                "Check the settings CARD_LLM_MODEL and ANSWER_LLM_MODEL."
            ) from error
        except anthropic.APIConnectionError as error:
            raise LLMError(_connection_problem(error)) from error
        except anthropic.AnthropicError as error:
            # "from None", because a traceback would show the original message, which may hold the key.
            raise LLMError(self._failure_message(error)) from None
        # Before anything looks at the answer: it is paid for, also when it can't be used.
        self._count_tokens_of(message)
        return message

    def _count_tokens_of(self, message: anthropic.types.Message) -> None:
        # The package checks no types, so "usage" and each number can be missing or anything else.
        usage = getattr(message, "usage", None)
        read = sum(token_number(getattr(usage, field, None)) for field in READ_TOKEN_FIELDS)
        self.count_tokens(read, token_number(getattr(usage, "output_tokens", None)))

    def _failure_message(self, error: anthropic.AnthropicError) -> str:
        if isinstance(error, anthropic.BadRequestError) and SEARCH_IS_OFF in str(error).casefold():
            return SEARCH_IS_OFF_MESSAGE
        return f"The Claude API call failed: {self._without_api_key(str(error))}"

    def _without_api_key(self, message: str) -> str:
        return message.replace(self.api_key, "[API key]")


def _connection_problem(error: anthropic.APIConnectionError) -> str:
    # For the package it is a timeout too when it could not connect in time.
    took_too_long = isinstance(error, anthropic.APITimeoutError)
    if took_too_long and not isinstance(error.__cause__, NEVER_CONNECTED):
        return "Claude did not answer in time."
    return "Could not reach the Claude API. Is this computer online?"


def _broke_off(error: BaseException | None, is_continuation: bool) -> bool:
    """Whether a search ended because the connection did, when Claude may have begun it and charged for it."""
    if not isinstance(error, anthropic.APIConnectionError):
        return False
    cause = error.__cause__
    was_connected = isinstance(cause, httpx2.RequestError) and not isinstance(cause, NEVER_CONNECTED)
    # Before a search goes on after a pause, Claude has already done a part of it.
    return is_continuation or was_connected


def _refuse_unfinished_answer(message: anthropic.types.Message) -> None:
    if message.stop_reason == "refusal":
        raise LLMError("Claude refused to answer this request.")
    if message.stop_reason == "max_tokens":
        raise LLMError("Claude's answer was too long, so it was cut off.")
    if message.stop_reason != "end_turn":
        raise LLMError(f"Claude did not finish its answer ({message.stop_reason}).")


def _texts(blocks: list) -> list[str]:
    """What the model wrote, without the thinking and the searches between it."""
    return [block.text for block in blocks if block.type == "text"]


def _after_last_search(blocks: list) -> list:
    """What came after the last result of a search. There must be one."""
    last_result = max(
        position for position, block in enumerate(blocks) if block.type == "web_search_tool_result"
    )
    return blocks[last_result + 1 :]


def _page_titles(blocks: list) -> dict[str, str]:
    """The title of every page that a search found, by its address."""
    page_titles = {}
    for block in blocks:
        # A search that failed has an error here instead of a list of pages.
        if block.type == "web_search_tool_result" and isinstance(block.content, list):
            page_titles |= {page.url: page.title for page in block.content}
    return page_titles
