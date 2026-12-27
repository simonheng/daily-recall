"""LLM provider for an Ollama server, on this computer or on another one in the home network."""

import json
from collections.abc import Iterator
from contextlib import contextmanager

import httpx

from quiz.llm.base import LLMError
from quiz.llm.ollama_stream import StreamedAnswer, parse_reply, read_answer, with_missing_brackets

# When the computer that runs Ollama is off or asleep, find out quickly.
CONNECT_TIMEOUT_SECONDS = 5.0
# How long Ollama may be silent. The answer is streamed, so this limits each wait and not the whole answer:
# for the first word, which a slow computer can take minutes to write, and then for each next piece.
SILENCE_TIMEOUT_SECONDS = 300.0

# How much text the model takes in, prompt and answer together. Ollama silently cuts off what does not fit,
# and its own default can be too small for the longest prompts.
CONTEXT_TOKENS = 8192
# The most the model may write, so that an answer that never ends still does. Far more than any card needs.
MAX_ANSWER_TOKENS = 4096


class OllamaProvider:
    def __init__(self, base_url: str, model: str, http_client: httpx.Client | None = None):
        self.base_url = base_url.strip().rstrip("/")
        self.model = model
        timeout = httpx.Timeout(SILENCE_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS)
        self.http_client = http_client or httpx.Client(timeout=timeout)

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        request_body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": True,
            # Ollama constrains the output to this JSON schema.
            "format": schema,
            "options": {"temperature": 0.3, "num_ctx": CONTEXT_TOKENS, "num_predict": MAX_ANSWER_TOKENS},
            # A model that can think otherwise starts with a long thinking block.
            "think": False,
        }
        return _answer_as_json(self._streamed_answer(request_body))

    def installed_models(self) -> list[str]:
        """The names of the models on this Ollama, such as "gemma4:12b"."""
        with self._reporting_connection_problems():
            response = self.http_client.get(f"{self.base_url}/api/tags")
        self._require_success(response)
        models = parse_reply(response.text).get("models")
        if not isinstance(models, list):
            return []
        return [str(model["name"]) for model in models if isinstance(model, dict) and "name" in model]

    def _streamed_answer(self, request_body: dict) -> StreamedAnswer:
        url = f"{self.base_url}/api/chat"
        # Leaving this block closes the connection, and then Ollama stops writing.
        with (
            self._reporting_connection_problems(),
            self.http_client.stream("POST", url, json=request_body) as response,
        ):
            self._require_success(response)
            return read_answer(response.iter_lines())

    @contextmanager
    def _reporting_connection_problems(self) -> Iterator[None]:
        """Turns what can go wrong between here and Ollama into an LLMError."""
        try:
            yield
        except (httpx.InvalidURL, httpx.UnsupportedProtocol) as error:
            raise LLMError(
                f"OLLAMA_URL is not a usable address: {self.base_url}. "
                "It should look like http://192.168.1.20:11434."
            ) from error
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            raise LLMError(
                f"Could not reach Ollama at {self.base_url}. Is the computer that runs it awake? Is Ollama "
                "open there, and may it accept connections from the network?"
            ) from error
        except httpx.TimeoutException as error:
            raise LLMError(f"Ollama at {self.base_url} did not answer in time.") from error
        except httpx.HTTPError as error:
            raise LLMError(f"The connection to Ollama at {self.base_url} broke off.") from error

    def _require_success(self, response: httpx.Response) -> None:
        if response.status_code != 200:
            # A streamed response has no text until it is read.
            response.read()
            raise LLMError(self._problem_in(response))

    def _problem_in(self, response: httpx.Response) -> str:
        # Ollama answers 404 when it does not have the model.
        if response.status_code == 404 and "model" in response.text:
            return (
                f"Ollama at {self.base_url} does not have the model {self.model}. "
                f"Run this on the computer with Ollama: ollama pull {self.model}"
            )
        return f"Ollama returned an error ({response.status_code}): {response.text[:200]}"


def _answer_as_json(answer: StreamedAnswer) -> dict:
    if answer.ran_into_blanks:
        return _parse_json_object(with_missing_brackets(answer.text.rstrip()))
    try:
        return _parse_json_object(answer.text)
    except LLMError as error:
        if answer.was_cut_off:
            raise LLMError("The model's answer was too long, so Ollama cut it off.") from error
        raise


def _parse_json_object(text: str) -> dict:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise LLMError("The model's answer was not valid JSON.") from error
    if not isinstance(parsed, dict):
        raise LLMError("The model's answer was not a JSON object.")
    return parsed
