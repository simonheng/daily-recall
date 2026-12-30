"""LLM provider for OpenAI, through its Responses API. One request is all we need, so httpx sends it."""

import re

import httpx

from quiz.llm.base import LLMError, TokenCounter, ignore_tokens, parse_json_object, token_number

RESPONSES_URL = "https://api.openai.com/v1/responses"
# The most the model may write, its thinking included. OpenAI advises to keep at least this much free.
MAX_OUTPUT_TOKENS = 25_000
CONNECT_TIMEOUT_SECONDS = 5.0
# The answer comes in one piece, after all the thinking.
ANSWER_TIMEOUT_SECONDS = 300.0
# An API key is made of these, the visible ASCII characters.
SENDABLE_KEY = re.compile(r"[!-~]+")

KEY_REFUSED = "OpenAI did not accept the API key. Check the setting OPENAI_API_KEY."
UNKNOWN_FORM = "OpenAI returned a response in an unknown form."


class OpenAIProvider:
    def __init__(
        self,
        api_key: str,
        model: str,
        http_client: httpx.Client | None = None,
        count_tokens: TokenCounter = ignore_tokens,
    ):
        self.api_key = api_key
        self.model = model
        timeout = httpx.Timeout(ANSWER_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS)
        self.http_client = http_client or httpx.Client(timeout=timeout)
        self.count_tokens = count_tokens

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        response = self._send(
            {
                "model": self.model,
                "input": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "max_output_tokens": MAX_OUTPUT_TOKENS,
                # "strict" makes the model keep to the schema.
                "text": {
                    "format": {"type": "json_schema", "name": "answer", "strict": True, "schema": schema}
                },
                # Otherwise OpenAI also keeps every answer, with the notes in it, for at least 30 days.
                "store": False,
            }
        )
        if response.status_code != 200:
            raise LLMError(self._problem_in(response))
        reply = _reply_in(response)
        # Before the answer is looked at: it is paid for, also when it can't be used.
        self._count_tokens_of(reply)
        try:
            text = _answer_text(reply)
        except (AttributeError, KeyError, TypeError) as error:
            # Something in the reply is not what it should be, such as a piece of text without its text.
            raise LLMError(UNKNOWN_FORM) from error
        return parse_json_object(text)

    def _send(self, request_body: dict) -> httpx.Response:
        # httpx fails on a key with a line break or a curly quote, and writes it into its error and its log.
        if not SENDABLE_KEY.fullmatch(self.api_key):
            raise LLMError(KEY_REFUSED)
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            return self.http_client.post(RESPONSES_URL, json=request_body, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            raise LLMError("Could not reach OpenAI. Is this computer online?") from error
        except httpx.TimeoutException as error:
            raise LLMError("OpenAI did not answer in time.") from error
        except httpx.HTTPError as error:
            raise LLMError("The connection to OpenAI broke off.") from error

    def _count_tokens_of(self, reply: dict) -> None:
        usage = reply.get("usage")
        if not isinstance(usage, dict):
            usage = {}
        # Both include what their "details" list, such as the cache and the thinking.
        self.count_tokens(token_number(usage.get("input_tokens")), token_number(usage.get("output_tokens")))

    def _problem_in(self, response: httpx.Response) -> str:
        """What to tell the user when OpenAI does not answer the request."""
        error = _error_in(response)
        if response.status_code == 401:
            return KEY_REFUSED
        if error.get("code") == "model_not_found":
            return (
                f"OpenAI does not know the model {self.model}. "
                "Check the settings CARD_LLM_MODEL and ANSWER_LLM_MODEL."
            )
        if response.status_code == 429:
            out_of_credit = (
                error.get("type") == "insufficient_quota" or error.get("code") == "credit_balance_exhausted"
            )
            if out_of_credit:
                return (
                    "Your OpenAI account has no credit left or has reached its limit. "
                    "Check the billing page of OpenAI."
                )
            return "OpenAI gets too many requests at the moment. Try again later."
        # The key is taken out before cutting, which could otherwise leave a part of it.
        details = str(error.get("message") or response.text).replace(self.api_key, "[API key]")
        return f"OpenAI returned an error ({response.status_code}): {details[:200]}"


def _error_in(response: httpx.Response) -> dict:
    """The "error" part of a reply, or an empty dict when it has none."""
    try:
        error = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        return {}
    return error if isinstance(error, dict) else {}


def _reply_in(response: httpx.Response) -> dict:
    try:
        reply = response.json()
    except ValueError as error:
        raise LLMError(UNKNOWN_FORM) from error
    if not isinstance(reply, dict) or not isinstance(reply.get("output"), list):
        raise LLMError(UNKNOWN_FORM)
    return reply


def _answer_text(reply: dict) -> str:
    """The text of a finished answer, without the reasoning that may come before it."""
    status = reply.get("status")
    if status != "completed":
        reason = (reply.get("incomplete_details") or {}).get("reason")
        if reason == "max_output_tokens":
            raise LLMError("OpenAI's answer was too long, so it was cut off.")
        raise LLMError(f"OpenAI did not finish its answer ({reason or status}).")

    parts = [
        part for item in reply["output"] if item.get("type") == "message" for part in item.get("content", [])
    ]
    if any(part.get("type") == "refusal" for part in parts):
        raise LLMError("OpenAI refused to answer this request.")
    return "".join(part["text"] for part in parts if part.get("type") == "output_text")
