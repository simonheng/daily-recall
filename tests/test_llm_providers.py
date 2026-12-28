import json
from collections.abc import Iterable, Iterator
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from quiz.config import Settings
from quiz.llm.anthropic import ANSWER_TOOL_NAME, AnthropicProvider
from quiz.llm.base import LLMError, get_provider
from quiz.llm.fake import FakeProvider
from quiz.llm.ollama import OllamaProvider

SCHEMA = {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]}


# --- Ollama ---


def ollama_with(handler) -> OllamaProvider:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OllamaProvider(base_url="http://ollama.test/", model="qwen3:8b", http_client=client)


def chat_reply(content: str) -> httpx.Response:
    """A whole answer in one line, as short answers can come."""
    return httpx.Response(200, json=piece(content) | {"done": True, "done_reason": "stop"})


def piece(content: str) -> dict:
    """One line of a streamed answer, while the model is still writing."""
    return {"message": {"role": "assistant", "content": content}, "done": False}


def last_line(done_reason: str = "stop") -> dict:
    return piece("") | {"done": True, "done_reason": done_reason}


class StreamedReply(httpx.SyncByteStream):
    """The lines Ollama sends one by one. An exception among them happens at that point."""

    def __init__(self, lines: Iterable[dict | str | Exception]):
        self.lines = lines
        self.lines_read = 0
        self.is_closed = False

    def __iter__(self) -> Iterator[bytes]:
        for line in self.lines:
            if isinstance(line, Exception):
                raise line
            self.lines_read += 1
            text = line if isinstance(line, str) else json.dumps(line)
            yield f"{text}\n".encode()

    def close(self) -> None:
        self.is_closed = True


def answer_from(reply: StreamedReply, status: int = 200) -> dict:
    provider = ollama_with(lambda request: httpx.Response(status, stream=reply))
    return provider.complete_json("s", "u", SCHEMA)


def streamed(*contents: str, done_reason: str = "stop") -> StreamedReply:
    return StreamedReply([*map(piece, contents), last_line(done_reason)])


def test_ollama_sends_chat_request_and_parses_json():
    sent_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_requests.append(request)
        return chat_reply('{"verdict": "correct"}')

    result = ollama_with(handler).complete_json("system text", "user text", SCHEMA)

    assert result == {"verdict": "correct"}
    request = sent_requests[0]
    assert str(request.url) == "http://ollama.test/api/chat"
    body = json.loads(request.content)
    assert body["model"] == "qwen3:8b"
    assert body["stream"] is True
    assert body["options"]["num_predict"] == 4096
    assert body["think"] is False
    assert body["format"] == SCHEMA
    assert body["messages"] == [
        {"role": "system", "content": "system text"},
        {"role": "user", "content": "user text"},
    ]


def test_ollama_gives_up_connecting_quickly_but_waits_long_for_an_answer():
    timeout = OllamaProvider(base_url="http://ollama.test", model="qwen3:8b").http_client.timeout

    assert timeout.connect == 5
    assert timeout.read == 300


@pytest.mark.parametrize("problem", [httpx.ConnectError("refused"), httpx.ConnectTimeout("asleep")])
def test_unreachable_ollama_says_where_and_what_to_check(problem):
    with pytest.raises(LLMError) as error:
        ollama_with(raising(problem)).complete_json("s", "u", SCHEMA)

    message = str(error.value)
    assert "Could not reach Ollama at http://ollama.test." in message
    assert "Is the computer that runs it awake?" in message
    assert "open" in message and "network" in message


@pytest.mark.parametrize(
    "problem, message",
    [
        (httpx.ReadTimeout("slow"), "in time"),
        (httpx.RemoteProtocolError("cut off"), "broke off"),
        (httpx.UnsupportedProtocol("no http://"), "OLLAMA_URL.*like http://192.168.1.20:11434"),
        (httpx.InvalidURL("bad port"), "OLLAMA_URL"),
    ],
)
def test_ollama_other_connection_problems_become_llm_errors(problem, message):
    with pytest.raises(LLMError, match=message):
        ollama_with(raising(problem)).complete_json("s", "u", SCHEMA)


def raising(problem: Exception):
    def handler(request: httpx.Request) -> httpx.Response:
        raise problem

    return handler


def test_missing_ollama_model_says_how_to_get_it():
    reply = httpx.Response(404, json={"error": "model 'qwen3:8b' not found"})

    with pytest.raises(LLMError, match="on the computer with Ollama: ollama pull qwen3:8b"):
        ollama_with(lambda request: reply).complete_json("s", "u", SCHEMA)


def test_ollama_http_error_status_becomes_llm_error():
    reply = httpx.Response(500, text="out of memory")

    with pytest.raises(LLMError, match="500.*out of memory"):
        ollama_with(lambda request: reply).complete_json("s", "u", SCHEMA)


@pytest.mark.parametrize("content", ["not json", "[1, 2]"])
def test_ollama_bad_model_output_becomes_llm_error(content):
    with pytest.raises(LLMError):
        ollama_with(lambda request: chat_reply(content)).complete_json("s", "u", SCHEMA)


@pytest.mark.parametrize("body", [[], {}, {"message": None}, {"message": {"content": None}}])
def test_ollama_reply_without_text_becomes_llm_error(body):
    with pytest.raises(LLMError):
        ollama_with(lambda request: httpx.Response(200, json=body)).complete_json("s", "u", SCHEMA)


def test_ollama_puts_a_streamed_answer_together():
    assert answer_from(streamed('{"verd', 'ict": "cor', 'rect"}')) == {"verdict": "correct"}


# A complete card, then blank characters without end, so the JSON is never closed.
UNCLOSED_CARD = '{"cards": [{"content": {"groups": ["a", "b"]}}'


def test_ollama_stops_an_answer_that_ends_in_endless_blanks():
    blanks = [piece("\n"), piece("  ")] * 1000
    reply = StreamedReply([piece(UNCLOSED_CARD), *blanks, last_line()])

    assert answer_from(reply) == {"cards": [{"content": {"groups": ["a", "b"]}}]}
    # 200 blank characters after the card are enough to know, and Ollama is told to stop.
    assert reply.lines_read < 200
    assert reply.is_closed


def test_ollama_reads_neatly_indented_json_to_the_end():
    card = {"cards": [{"content": {"events": [{"text": f"event {n}", "quote": "q"} for n in range(40)]}}]}
    indented = json.dumps(card, indent=12)

    assert answer_from(streamed(*indented)) == card


@pytest.mark.parametrize(
    "written, answer",
    [
        ('{"a": "]} and {[", "b": [1', {"a": "]} and {[", "b": [1]}),
        (r'''{"a": "a \"quoted [word", "b": {"c": "\\"''', {"a": 'a "quoted [word', "b": {"c": "\\"}}),
        ('{"cards": []}', {"cards": []}),
    ],
)
def test_ollama_closes_only_the_brackets_that_are_open(written, answer):
    assert answer_from(streamed(written, " " * 200)) == answer


@pytest.mark.parametrize(
    "written",
    ['{"a": "cut off in a str', '{"a": 1,', '{"a":', "[1, 2", ""],
)
def test_ollama_endless_blanks_after_half_an_answer_become_llm_error(written):
    with pytest.raises(LLMError, match="not (valid JSON|a JSON object)"):
        answer_from(streamed(written, "\n" * 200))


def test_ollama_says_when_an_answer_was_too_long():
    # Closing the brackets would make this JSON, but the rest of the answer is missing.
    with pytest.raises(LLMError, match="answer was too long"):
        answer_from(streamed('{"cards": [{"a": 1}', done_reason="length"))


def test_ollama_uses_an_answer_that_is_complete_at_the_length_limit():
    assert answer_from(streamed('{"cards": []}', done_reason="length")) == {"cards": []}


def test_ollama_error_halfway_through_the_answer_becomes_llm_error():
    reply = StreamedReply([piece('{"cards"'), {"error": "model runner has crashed"}])

    with pytest.raises(LLMError, match="model runner has crashed"):
        answer_from(reply)


@pytest.mark.parametrize(
    "lines, message",
    [
        ([], "broke off"),
        ([piece('{"cards": []}')], "broke off"),
        ([piece('{"cards"'), httpx.ReadTimeout("slow")], "in time"),
        ([piece('{"cards"'), httpx.RemoteProtocolError("cut off")], "broke off"),
        ([piece('{"cards"'), "<html>"], "not JSON"),
    ],
)
def test_ollama_answer_that_goes_wrong_halfway_becomes_llm_error(lines, message):
    with pytest.raises(LLMError, match=message):
        answer_from(StreamedReply(lines))


@pytest.mark.parametrize(
    "status, body, message",
    [
        (404, {"error": "model 'qwen3:8b' not found"}, "ollama pull qwen3:8b"),
        (500, "out of memory", "500.*out of memory"),
    ],
)
def test_ollama_reads_why_a_streamed_request_failed(status, body, message):
    with pytest.raises(LLMError, match=message):
        answer_from(StreamedReply([body]), status)


def test_ollama_lists_its_models():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://ollama.test/api/tags"
        return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}, {"name": "mistral:latest"}]})

    assert ollama_with(handler).installed_models() == ["qwen3:8b", "mistral:latest"]


# --- Anthropic ---


class FakeMessages:
    def __init__(self, result):
        self.result = result
        self.create_kwargs = None

    def create(self, **kwargs):
        self.create_kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def anthropic_with(result) -> tuple[AnthropicProvider, FakeMessages]:
    messages = FakeMessages(result)
    client = SimpleNamespace(messages=messages)
    return AnthropicProvider(api_key="", model="claude-haiku-5-5", client=client), messages


def tool_use_message(tool_input: dict) -> SimpleNamespace:
    text_block = SimpleNamespace(type="text", text="Here you go")
    tool_block = SimpleNamespace(type="tool_use", name=ANSWER_TOOL_NAME, input=tool_input)
    return SimpleNamespace(content=[text_block, tool_block])


def test_anthropic_forces_tool_call_and_returns_its_input():
    provider, messages = anthropic_with(tool_use_message({"verdict": "wrong"}))

    result = provider.complete_json("system text", "user text", SCHEMA)

    assert result == {"verdict": "wrong"}
    kwargs = messages.create_kwargs
    assert kwargs["model"] == "claude-haiku-5-5"
    assert kwargs["system"] == "system text"
    assert kwargs["messages"] == [{"role": "user", "content": "user text"}]
    assert kwargs["tools"][0]["input_schema"] == SCHEMA
    assert kwargs["tool_choice"] == {"type": "tool", "name": ANSWER_TOOL_NAME}


def test_anthropic_without_tool_call_raises_llm_error():
    provider, _ = anthropic_with(SimpleNamespace(content=[SimpleNamespace(type="text", text="no")]))

    with pytest.raises(LLMError):
        provider.complete_json("s", "u", SCHEMA)


CLAUDE_REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def claude_error(error_class: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
    return error_class("details", response=httpx.Response(status, request=CLAUDE_REQUEST), body=None)


@pytest.mark.parametrize(
    "error, message",
    [
        (
            anthropic.APIConnectionError(request=CLAUDE_REQUEST),
            "Could not reach the Claude API.*this computer",
        ),
        (
            claude_error(anthropic.AuthenticationError, 401),
            r"^Claude did not accept the API key\. Check the setting ANTHROPIC_API_KEY\.$",
        ),
        (
            claude_error(anthropic.NotFoundError, 404),
            r"^Claude does not know the model \S+\. Check the setting ANTHROPIC_MODEL\.$",
        ),
        (claude_error(anthropic.RateLimitError, 429), "The Claude API call failed: details"),
    ],
)
def test_anthropic_api_errors_become_llm_errors(error, message):
    provider, _ = anthropic_with(error)

    with pytest.raises(LLMError, match=message):
        provider.complete_json("s", "u", SCHEMA)


def test_anthropic_without_api_key_raises_llm_error():
    with pytest.raises(LLMError, match=r"^ANTHROPIC_API_KEY is not set\.$"):
        AnthropicProvider(api_key="", model="claude-haiku-5-5")


# --- get_provider and FakeProvider ---


def test_get_provider_picks_provider_from_settings():
    ollama_settings = Settings(_env_file=None, llm_provider="ollama")
    anthropic_settings = Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="test-key")

    assert isinstance(get_provider(ollama_settings), OllamaProvider)
    assert isinstance(get_provider(anthropic_settings), AnthropicProvider)


def test_ollama_model_is_gemma_unless_set_otherwise():
    # The declared default, so that no .env or environment variable can change the outcome.
    assert Settings.model_fields["ollama_model"].default == "gemma4:12b"


def test_fake_provider_returns_responses_in_order_and_records_calls():
    provider = FakeProvider([{"n": 1}, LLMError("down")])

    assert provider.complete_json("s", "u", SCHEMA) == {"n": 1}
    with pytest.raises(LLMError, match="down"):
        provider.complete_json("s2", "u2", SCHEMA)
    with pytest.raises(LLMError, match="no responses left"):
        provider.complete_json("s3", "u3", SCHEMA)
    assert [call.user for call in provider.calls] == ["u", "u2", "u3"]
