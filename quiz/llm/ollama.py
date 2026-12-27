"""LLM provider for an Ollama server, on this computer or on another one in the home network."""

import json

import httpx

from quiz.llm.base import LLMError

# When the computer that runs Ollama is off or asleep, find out quickly. A local model that is working on an
# answer can take minutes, so then wait long before giving up.
CONNECT_TIMEOUT_SECONDS = 5.0
ANSWER_TIMEOUT_SECONDS = 300.0

# How much text the model takes in, prompt and answer together. Ollama silently cuts off what does not fit,
# and its own default can be too small for the longest prompts.
CONTEXT_TOKENS = 8192


class OllamaProvider:
    def __init__(self, base_url: str, model: str, http_client: httpx.Client | None = None):
        self.base_url = base_url.strip().rstrip("/")
        self.model = model
        timeout = httpx.Timeout(ANSWER_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS)
        self.http_client = http_client or httpx.Client(timeout=timeout)

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        request_body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            # Ollama constrains the output to this JSON schema.
            "format": schema,
            "options": {"temperature": 0.3, "num_ctx": CONTEXT_TOKENS},
            # A model that can think otherwise starts with a long thinking block.
            "think": False,
        }
        response_data = self._request("POST", "/api/chat", request_body)
        message = response_data.get("message")
        message_text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(message_text, str):
            raise LLMError("Ollama's answer has no text from the model.")
        return _parse_json_object(message_text)

    def installed_models(self) -> list[str]:
        """The names of the models on this Ollama, such as "gemma4:12b"."""
        models = self._request("GET", "/api/tags").get("models")
        if not isinstance(models, list):
            return []
        return [str(model["name"]) for model in models if isinstance(model, dict) and "name" in model]

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            response = self.http_client.request(method, f"{self.base_url}{path}", json=body)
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

        if response.status_code != 200:
            raise LLMError(self._problem_in(response))
        return _parse_response(response)

    def _problem_in(self, response: httpx.Response) -> str:
        # Ollama answers 404 when it does not have the model.
        if response.status_code == 404 and "model" in response.text:
            return (
                f"Ollama at {self.base_url} does not have the model {self.model}. "
                f"Run this on the computer with Ollama: ollama pull {self.model}"
            )
        return f"Ollama returned an error ({response.status_code}): {response.text[:200]}"


def _parse_response(response: httpx.Response) -> dict:
    try:
        response_data = response.json()
    except ValueError as error:
        raise LLMError("Ollama returned a response that is not JSON.") from error
    if not isinstance(response_data, dict):
        raise LLMError("Ollama returned a response in an unknown form.")
    return response_data


def _parse_json_object(text: str) -> dict:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise LLMError("The model's answer was not valid JSON.") from error
    if not isinstance(parsed, dict):
        raise LLMError("The model's answer was not a JSON object.")
    return parsed
