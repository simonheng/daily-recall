import json
import traceback
from collections.abc import Iterable, Iterator
from types import SimpleNamespace

import anthropic
import httpx
import httpx2
import pytest

from quiz.llm.ai_chosen import suggest_schema
from quiz.llm.answer_prompts import GRADING_SCHEMA
from quiz.llm.anthropic import AnthropicProvider
from quiz.llm.base import (
    LLMError,
    SearchedAnswer,
    ignore_tokens,
    token_number,
)
from quiz.llm.card_prompts import GENERATION_PROMPT
from quiz.llm.fake import FakeProvider
from quiz.llm.ollama import OllamaProvider
from quiz.llm.openai import OpenAIProvider
from quiz.llm.providers import get_answer_checker, get_card_maker
from quiz.llm.timeline import TIMELINE_SCHEMA, YEARS_SCHEMA
from quiz.question_types.compare_topics import COMPARISON_PROMPT
from quiz.question_types.defend_view import OBJECTION_SCHEMA
from quiz.question_types.free_text import ANSWER_CHECK_SCHEMA, SHORTEN_SCHEMA
from quiz.question_types.registry import PUZZLE_CHECKS, SPECIAL_PROMPTS
from quiz.question_types.who_am_i import GUESS_SCHEMA
from tests.llm_settings import (
    CLAUDE_CHECKS_ANSWERS,
    CLAUDE_FOR_BOTH,
    CLAUDE_MAKES_CARDS,
    OPENAI_CHECKS_ANSWERS,
    OPENAI_FOR_BOTH,
    OPENAI_MAKES_CARDS,
    llm_settings,
)

SCHEMA = {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]}


class Counted(list):
    """A counter of tokens that keeps what it is given: (read, written) per request."""

    def __call__(self, read: int, written: int) -> None:
        self.append((read, written))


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


UNUSABLE_ADDRESS = (
    r"^This is not a usable address for Ollama: http://ollama\.test\. It should look like "
    r"http://192\.168\.1\.20:11434\. Check the setting OLLAMA_URL\.$"
)


@pytest.mark.parametrize(
    "problem, message",
    [
        (httpx.ReadTimeout("slow"), "in time"),
        (httpx.RemoteProtocolError("cut off"), "broke off"),
        (httpx.UnsupportedProtocol("no http://"), UNUSABLE_ADDRESS),
        (httpx.InvalidURL("bad port"), UNUSABLE_ADDRESS),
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


def counted_from(reply: StreamedReply) -> tuple[Counted, dict | None]:
    """What was counted for this reply, and the answer, or None when it can't be used."""
    counted = Counted()
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, stream=reply)))
    provider = OllamaProvider(
        base_url="http://ollama.test", model="qwen3:8b", http_client=client, count_tokens=counted
    )
    try:
        return counted, provider.complete_json("s", "u", SCHEMA)
    except LLMError:
        return counted, None


def reply_with_numbers(*contents: str, **numbers: object) -> StreamedReply:
    return StreamedReply([*map(piece, contents), last_line() | numbers])


@pytest.mark.parametrize(
    "content, answer", [('{"a": 1}', {"a": 1}), ("no JSON", None)], ids=["JSON", "no JSON"]
)
def test_ollama_counts_both_numbers_of_the_last_line(content, answer):
    reply = reply_with_numbers(content, prompt_eval_count=900, eval_count=70)

    assert counted_from(reply) == ([(900, 70)], answer)


@pytest.mark.parametrize(
    "numbers, counted",
    [
        ({"eval_count": 70}, (0, 70)),
        ({}, (0, 0)),
        ({"prompt_eval_count": None, "eval_count": "70"}, (0, 0)),
    ],
    ids=["the prompt was cached", "no numbers", "numbers of another type"],
)
def test_ollama_counts_a_number_it_leaves_out_as_nothing(numbers, counted):
    reply = reply_with_numbers('{"a": 1}', **numbers)

    assert counted_from(reply) == ([counted], {"a": 1})


def test_ollama_answer_that_is_stopped_at_endless_blanks_still_comes():
    reply = reply_with_numbers('{"a": 1}', " " * 200, prompt_eval_count=900, eval_count=70)

    assert counted_from(reply) == ([(0, 0)], {"a": 1})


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


def anthropic_with(
    result, api_key: str = "test-key", count_tokens=ignore_tokens
) -> tuple[AnthropicProvider, FakeMessages]:
    messages = FakeMessages(result)
    client = SimpleNamespace(messages=messages)
    provider = AnthropicProvider(
        api_key=api_key, model="claude-haiku-5-5", client=client, count_tokens=count_tokens
    )
    return provider, messages


def claude_usage(input_tokens=1, output_tokens=1, cache_creation=None, cache_read=None) -> SimpleNamespace:
    return SimpleNamespace(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_creation_input_tokens=cache_creation,
        cache_read_input_tokens=cache_read,
    )


def text_block(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


THINKING_BLOCK = SimpleNamespace(type="thinking", thinking='{"verdict": "thought"}', signature="signed")


def claude_message(
    *blocks: SimpleNamespace, stop_reason: str = "end_turn", usage: SimpleNamespace | None = None
) -> SimpleNamespace:
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason, usage=usage or claude_usage())


def test_anthropic_gives_up_connecting_quickly_and_waits_as_long_as_the_others_for_an_answer():
    client = AnthropicProvider(api_key="test-key", model="claude-haiku-5-5").client

    assert client.timeout.connect == 5
    assert client.timeout.read == 300
    # The package still tries a normal request again.
    assert client.max_retries == anthropic.DEFAULT_MAX_RETRIES


def test_anthropic_asks_for_an_answer_in_a_fixed_form():
    provider, messages = anthropic_with(claude_message(text_block('{"verdict": "wrong"}')))

    result = provider.complete_json("system text", "user text", SCHEMA)

    assert result == {"verdict": "wrong"}
    kwargs = messages.create_kwargs
    assert kwargs["model"] == "claude-haiku-5-5"
    assert kwargs["max_tokens"] == 16_000
    assert kwargs["system"] == "system text"
    assert kwargs["messages"] == [{"role": "user", "content": "user text"}]
    assert kwargs["output_config"] == {
        "format": {"type": "json_schema", "schema": anthropic.transform_schema(SCHEMA)}
    }
    # Some models refuse a forced tool call, and refuse to have thinking turned off.
    assert not {"tools", "tool_choice", "thinking"} & kwargs.keys()


APP_SCHEMAS = {
    "normal cards": GENERATION_PROMPT.schema,
    "comparison": COMPARISON_PROMPT.schema,
    "grade and verdict": GRADING_SCHEMA,
    "answer check": ANSWER_CHECK_SCHEMA,
    "shorter answer": SHORTEN_SCHEMA,
    "guess": GUESS_SCHEMA,
    "objection": OBJECTION_SCHEMA,
    "AI-chosen cards": suggest_schema(5),
    "timeline": TIMELINE_SCHEMA,
    "years of a timeline": YEARS_SCHEMA,
    **{f"card of {kind}": prompt.schema for kind, prompt in SPECIAL_PROMPTS.items()},
    **{f"check of {kind}": check.schema for kind, check in PUZZLE_CHECKS.items()},
}


def schema_parts(schema: object) -> Iterator[dict]:
    """The schema and every schema in it."""
    if isinstance(schema, dict):
        yield schema
    children = schema.values() if isinstance(schema, dict) else schema if isinstance(schema, list) else []
    for child in children:
        yield from schema_parts(child)


@pytest.mark.parametrize("schema", APP_SCHEMAS.values(), ids=APP_SCHEMAS.keys())
def test_anthropic_accepts_the_form_of_every_answer_of_the_app(schema):
    """Claude refuses a schema with maxItems, and one whose objects may have other properties."""
    original = json.dumps(schema)
    provider, messages = anthropic_with(claude_message(text_block("{}")))

    provider.complete_json("s", "u", schema)

    parts = list(schema_parts(messages.create_kwargs["output_config"]["format"]["schema"]))
    assert not any("maxItems" in part for part in parts)
    objects = [part for part in parts if part.get("type") == "object"]
    assert objects
    assert all(part["additionalProperties"] is False for part in objects)
    # Ollama does use maxItems, so the app's own schema stays as it is.
    assert json.dumps(schema) == original


def test_anthropic_reads_the_answer_after_the_thinking():
    provider, _ = anthropic_with(claude_message(THINKING_BLOCK, text_block('{"verdict": "correct"}')))

    assert provider.complete_json("s", "u", SCHEMA) == {"verdict": "correct"}


@pytest.mark.parametrize(
    "stop_reason, message",
    [
        ("refusal", r"^Claude refused to answer this request\.$"),
        ("max_tokens", r"^Claude's answer was too long, so it was cut off\.$"),
        ("pause_turn", r"^Claude did not finish its answer \(pause_turn\)\.$"),
    ],
)
def test_anthropic_answer_that_is_not_finished_is_an_llm_error(stop_reason, message):
    # A complete answer in the text, so that only the reason for stopping can refuse it.
    reply = claude_message(text_block('{"verdict": "correct"}'), stop_reason=stop_reason)
    provider, _ = anthropic_with(reply)

    with pytest.raises(LLMError, match=message):
        provider.complete_json("s", "u", SCHEMA)


@pytest.mark.parametrize(
    "blocks",
    [[], [THINKING_BLOCK], [text_block("no")], [text_block("[1, 2]")]],
    ids=["nothing", "only thinking", "not JSON", "not an object"],
)
def test_anthropic_answer_without_a_json_object_is_an_llm_error(blocks):
    provider, _ = anthropic_with(claude_message(*blocks))

    with pytest.raises(LLMError, match="not (valid JSON|a JSON object)"):
        provider.complete_json("s", "u", SCHEMA)


def test_the_api_key_is_not_in_the_message_of_a_failed_call():
    error = anthropic.AnthropicError("Bad header: sk-test-123")
    provider, _ = anthropic_with(error, api_key="sk-test-123")

    with pytest.raises(LLMError) as failure:
        provider.complete_json("s", "u", SCHEMA)

    assert str(failure.value) == "The Claude API call failed: Bad header: [API key]"
    # A traceback would otherwise show the original message, with the key.
    assert failure.value.__suppress_context__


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
            (
                r"^Claude does not know the model \S+\. "
                r"Check the settings CARD_LLM_MODEL and ANSWER_LLM_MODEL\.$"
            ),
        ),
        (claude_error(anthropic.RateLimitError, 429), "The Claude API call failed: details"),
    ],
)
def test_anthropic_api_errors_become_llm_errors(error, message):
    provider, _ = anthropic_with(error)

    with pytest.raises(LLMError, match=message):
        provider.complete_json("s", "u", SCHEMA)


def test_anthropic_counts_all_that_was_read_and_what_was_written():
    counted = Counted()
    usage = claude_usage(input_tokens=100, output_tokens=40, cache_creation=2000, cache_read=30_000)
    reply = claude_message(text_block('{"verdict": "correct"}'), usage=usage)
    provider, _ = anthropic_with(reply, count_tokens=counted)

    provider.complete_json("s", "u", SCHEMA)

    assert counted == [(32_100, 40)]


def test_anthropic_counts_cache_numbers_that_are_none_as_nothing():
    counted = Counted()
    reply = claude_message(text_block("{}"), usage=claude_usage(input_tokens=100, output_tokens=40))
    provider, _ = anthropic_with(reply, count_tokens=counted)

    provider.complete_json("s", "u", SCHEMA)

    assert counted == [(100, 40)]


@pytest.mark.parametrize(
    "usage",
    [None, "many", SimpleNamespace(), claude_usage("100", 4.5, True, -3)],
    ids=["null", "a text", "without numbers", "numbers of another type"],
)
def test_anthropic_answer_comes_whatever_its_usage_is(usage):
    counted = Counted()
    reply = claude_message(text_block('{"verdict": "correct"}'))
    reply.usage = usage
    provider, _ = anthropic_with(reply, count_tokens=counted)

    assert provider.complete_json("s", "u", SCHEMA) == {"verdict": "correct"}
    assert counted == [(0, 0)]


def test_anthropic_answer_without_any_usage_comes_through_the_package():
    message = json.loads(claude_reply(written('{"verdict": "correct"}')).content)
    del message["usage"]
    counted = Counted()
    provider, _ = searching_claude(httpx2.Response(200, json=message), count_tokens=counted)

    assert provider.complete_json("s", "u", SCHEMA) == {"verdict": "correct"}
    assert counted == [(0, 0)]


@pytest.mark.parametrize(
    "stop_reason, text",
    [("refusal", "{}"), ("max_tokens", '{"verdict": '), ("end_turn", "no JSON")],
    ids=["refused", "cut off", "not JSON"],
)
def test_anthropic_counts_an_answer_that_can_not_be_used_once(stop_reason, text):
    counted = Counted()
    usage = claude_usage(input_tokens=100, output_tokens=40)
    reply = claude_message(text_block(text), stop_reason=stop_reason, usage=usage)
    provider, _ = anthropic_with(reply, count_tokens=counted)

    with pytest.raises(LLMError):
        provider.complete_json("s", "u", SCHEMA)

    assert counted == [(100, 40)]


def test_anthropic_counts_nothing_when_the_call_fails():
    counted = Counted()
    error = claude_error(anthropic.RateLimitError, 429)
    provider, _ = anthropic_with(error, count_tokens=counted)

    with pytest.raises(LLMError):
        provider.complete_json("s", "u", SCHEMA)

    assert counted == []


# --- Anthropic: searching the web ---

SEARCH_KEY = "sk-ant-secret-1234567890"
TOMATO = ("https://en.wikipedia.org/wiki/Tomato", "Tomato - Wikipedia")
ROME = ("https://www.example.edu/rome", "Food in Rome")
GARUM = ("https://www.example.org/garum", "Garum")
NO_CARDS = '{"cards": []}'


def searching_claude(
    *replies: httpx2.Response | Exception, count_tokens=ignore_tokens
) -> tuple[AnthropicProvider, list[dict]]:
    """A provider with the real package, answered here instead of by Anthropic. The list gets the JSON of
    every request that is sent.
    """
    requests = []
    remaining = list(replies)

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(json.loads(request.content))
        reply = remaining.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    http_client = httpx2.Client(transport=httpx2.MockTransport(handler))
    client = anthropic.Anthropic(api_key=SEARCH_KEY, base_url="https://claude.test", http_client=http_client)
    provider = AnthropicProvider(
        api_key=SEARCH_KEY, model="claude-haiku-5-5", client=client, count_tokens=count_tokens
    )
    return provider, requests


def claude_reply(*blocks: dict, stop_reason: str = "end_turn", usage: dict | None = None) -> httpx2.Response:
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": list(blocks),
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": usage or {"input_tokens": 1, "output_tokens": 1},
    }
    return httpx2.Response(200, json=message)


def written(text: str) -> dict:
    return {"type": "text", "text": text}


def searched_for(number: int) -> dict:
    query = {"query": "Roman food"}
    return {"type": "server_tool_use", "id": f"srvtoolu_{number}", "name": "web_search", "input": query}


def found(number: int, *pages: tuple[str, str]) -> dict:
    results = [
        {
            "type": "web_search_result",
            "url": url,
            "title": title,
            "encrypted_content": "abc",
            "page_age": None,
        }
        for url, title in pages
    ]
    return {"type": "web_search_tool_result", "tool_use_id": f"srvtoolu_{number}", "content": results}


def search_failed(number: int) -> dict:
    error = {"type": "web_search_tool_result_error", "error_code": "max_uses_exceeded"}
    return {"type": "web_search_tool_result", "tool_use_id": f"srvtoolu_{number}", "content": error}


def search(provider: AnthropicProvider) -> SearchedAnswer:
    return provider.search_and_complete_json("system text", "user text", SCHEMA)


def test_anthropic_searches_at_most_three_times_for_one_request_with_a_fixed_form():
    provider, requests = searching_claude(claude_reply(found(1, TOMATO), written(NO_CARDS)))

    assert search(provider) == SearchedAnswer({"cards": []}, dict([TOMATO]))

    [request] = requests
    assert request["model"] == "claude-haiku-5-5"
    assert request["max_tokens"] == 16_000
    assert request["system"] == "system text"
    assert request["messages"] == [{"role": "user", "content": "user text"}]
    assert request["tools"] == [{"type": "web_search_20250305", "name": "web_search", "max_uses": 3}]
    assert request["output_config"] == {
        "format": {"type": "json_schema", "schema": anthropic.transform_schema(SCHEMA)}
    }


def test_anthropic_waits_longer_for_a_search_than_for_another_answer():
    waits = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        waits.append(request.extensions["timeout"]["read"])
        return claude_reply(found(1, TOMATO), written(NO_CARDS))

    provider = AnthropicProvider(api_key=SEARCH_KEY, model="claude-haiku-5-5")
    # The client that the provider made, answered here instead of by Anthropic.
    http_client = httpx2.Client(transport=httpx2.MockTransport(handler))
    provider.client = provider.client.with_options(http_client=http_client)

    provider.complete_json("system text", "user text", SCHEMA)
    search(provider)

    assert waits == [300, 600]


@pytest.mark.parametrize(
    "failure",
    [
        httpx2.Response(500, json={}),
        httpx2.Response(529, json={}),
        httpx2.ReadTimeout("slow"),
        httpx2.ConnectError("offline"),
    ],
    ids=["server error", "overloaded", "too slow", "no connection"],
)
def test_anthropic_never_repeats_a_search_that_failed(failure):
    provider, requests = searching_claude(failure, failure, failure)

    with pytest.raises(LLMError):
        search(provider)

    assert len(requests) == 1


BROKE_OFF = "The connection to Claude broke off during the search. It may still have cost money."
NOT_REACHED = "Could not reach the Claude API. Is this computer online?"


@pytest.mark.parametrize(
    "failure, message",
    [
        (httpx2.ReadTimeout("slow"), BROKE_OFF),
        (httpx2.WriteTimeout("slow"), BROKE_OFF),
        (httpx2.ReadError("reset"), BROKE_OFF),
        (httpx2.RemoteProtocolError("cut off"), BROKE_OFF),
        (httpx2.ConnectError("offline"), NOT_REACHED),
        (httpx2.ConnectTimeout("asleep"), NOT_REACHED),
    ],
    ids=["too slow", "too slow to send", "reset", "cut off", "no connection", "no connection in time"],
)
def test_anthropic_says_that_a_search_that_broke_off_may_have_cost_money(failure, message):
    provider, _ = searching_claude(failure)

    with pytest.raises(LLMError) as problem:
        search(provider)

    assert str(problem.value) == message


@pytest.mark.parametrize(
    "failure, message",
    [
        (httpx2.ReadTimeout("slow"), "Claude did not answer in time."),
        (httpx2.WriteTimeout("slow"), "Claude did not answer in time."),
        (httpx2.ConnectTimeout("asleep"), NOT_REACHED),
    ],
    ids=["too slow", "too slow to send", "no connection in time"],
)
def test_anthropic_says_when_another_request_took_too_long(failure, message):
    provider, _ = searching_claude(failure)
    # Without the package's retries, which wait in between.
    provider.client = provider.client.with_options(max_retries=0)

    with pytest.raises(LLMError) as problem:
        provider.complete_json("system text", "user text", SCHEMA)

    assert str(problem.value) == message


def test_anthropic_that_is_lost_after_a_pause_may_have_cost_money_too():
    paused = claude_reply(searched_for(1), found(1, TOMATO), stop_reason="pause_turn")
    provider, requests = searching_claude(paused, httpx2.ConnectError("offline"))

    with pytest.raises(LLMError) as problem:
        search(provider)

    assert str(problem.value) == BROKE_OFF
    assert len(requests) == 2


@pytest.mark.parametrize(
    "blocks",
    [
        [written(NO_CARDS), searched_for(1), found(1, TOMATO)],
        [found(1, TOMATO), written(NO_CARDS), searched_for(2), found(2, ROME)],
        [found(1, TOMATO), written(NO_CARDS), searched_for(2), search_failed(2)],
    ],
    ids=["only before the search", "only between searches", "before a search that failed"],
)
def test_anthropic_does_not_take_a_text_from_before_the_last_search_as_the_answer(blocks):
    provider, _ = searching_claude(claude_reply(*blocks))

    with pytest.raises(LLMError, match="not valid JSON"):
        search(provider)


def test_anthropic_reads_the_json_from_the_last_text_block():
    reply = claude_reply(
        written("I will search for this."),
        searched_for(1),
        found(1, TOMATO),
        written('{"cards": ["an earlier text"]}'),
        searched_for(2),
        found(2, ROME),
        written(NO_CARDS),
    )
    provider, _ = searching_claude(reply)

    assert search(provider).answer == {"cards": []}


def test_anthropic_collects_the_pages_of_every_search_and_skips_one_that_failed():
    reply = claude_reply(
        searched_for(1),
        found(1, TOMATO, ROME),
        searched_for(2),
        search_failed(2),
        searched_for(3),
        found(3, GARUM),
        written(NO_CARDS),
    )
    provider, _ = searching_claude(reply)

    assert search(provider).page_titles == dict([TOMATO, ROME, GARUM])


@pytest.mark.parametrize(
    "blocks",
    [[], [searched_for(1), search_failed(1)], [searched_for(1), found(1)]],
    ids=["no search", "only an error", "no results"],
)
def test_anthropic_search_without_any_page_is_an_llm_error(blocks):
    provider, _ = searching_claude(claude_reply(*blocks, written(NO_CARDS)))

    with pytest.raises(LLMError) as failure:
        search(provider)

    assert str(failure.value) == "The search on the internet found no pages. Try again later."


def test_anthropic_lets_a_paused_search_finish():
    first = [written("Searching."), searched_for(1), found(1, TOMATO), searched_for(2)]
    second = [found(2, ROME), searched_for(3)]
    third = [found(3, GARUM), written(NO_CARDS)]
    provider, requests = searching_claude(
        claude_reply(*first, stop_reason="pause_turn"),
        claude_reply(*second, stop_reason="pause_turn"),
        claude_reply(*third),
    )

    assert search(provider) == SearchedAnswer({"cards": []}, dict([TOMATO, ROME, GARUM]))

    question = {"role": "user", "content": "user text"}
    first_part = {"role": "assistant", "content": first}
    second_part = {"role": "assistant", "content": second}
    assert [request["messages"] for request in requests] == [
        [question],
        [question, first_part],
        [question, first_part, second_part],
    ]
    assert all(request["tools"] == requests[0]["tools"] for request in requests)


FIRST_USAGE = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 1000}
SECOND_USAGE = {"input_tokens": 20, "output_tokens": 7, "cache_creation_input_tokens": 300}


@pytest.mark.parametrize(
    "blocks",
    [[found(1, TOMATO), written(NO_CARDS)], [written(NO_CARDS)]],
    ids=["with pages", "finding no pages"],
)
def test_anthropic_counts_each_part_of_a_paused_search(blocks):
    counted = Counted()
    paused = claude_reply(searched_for(1), search_failed(1), stop_reason="pause_turn", usage=FIRST_USAGE)
    provider, _ = searching_claude(paused, claude_reply(*blocks, usage=SECOND_USAGE), count_tokens=counted)

    if len(blocks) == 1:
        with pytest.raises(LLMError, match="found no pages"):
            search(provider)
    else:
        search(provider)

    assert counted == [(1010, 5), (320, 7)]


def test_anthropic_counts_the_parts_of_a_search_that_came_before_it_broke_off():
    counted = Counted()
    paused = claude_reply(found(1, TOMATO), stop_reason="pause_turn", usage=FIRST_USAGE)
    provider, _ = searching_claude(paused, httpx2.ReadTimeout("slow"), count_tokens=counted)

    with pytest.raises(LLMError):
        search(provider)

    assert counted == [(1010, 5)]


def test_anthropic_gives_up_on_a_search_after_three_continuations():
    paused = claude_reply(searched_for(1), found(1, TOMATO), stop_reason="pause_turn")
    provider, requests = searching_claude(*[paused] * 5)

    with pytest.raises(LLMError) as failure:
        search(provider)

    assert str(failure.value) == "Claude did not finish its answer (pause_turn)."
    assert len(requests) == 4


@pytest.mark.parametrize(
    "stop_reason, message",
    [("refusal", "refused to answer"), ("max_tokens", "too long, so it was cut off")],
)
def test_anthropic_search_that_is_not_finished_is_an_llm_error(stop_reason, message):
    reply = claude_reply(found(1, TOMATO), written(NO_CARDS), stop_reason=stop_reason)
    provider, _ = searching_claude(reply)

    with pytest.raises(LLMError, match=message):
        search(provider)


def bad_request(message: str) -> httpx2.Response:
    error = {"type": "invalid_request_error", "message": message}
    return httpx2.Response(400, json={"type": "error", "error": error})


@pytest.mark.parametrize(
    "message",
    ["Web search is not enabled for this organization.", "WEB SEARCH IS NOT ENABLED for " + SEARCH_KEY],
)
def test_anthropic_says_when_web_search_is_switched_off(message):
    provider, requests = searching_claude(bad_request(message))

    with pytest.raises(LLMError) as failure:
        search(provider)

    assert str(failure.value) == (
        "Web search is switched off for your Claude account. Switch it on in the Claude Console, "
        "under Capabilities."
    )
    assert SEARCH_KEY not in "".join(traceback.format_exception(failure.value))
    assert len(requests) == 1


def test_anthropic_tells_another_refused_search_without_the_key():
    provider, _ = searching_claude(bad_request(f"Something else about {SEARCH_KEY}"))

    with pytest.raises(LLMError, match="The Claude API call failed: .*Something else") as failure:
        search(provider)

    assert SEARCH_KEY not in "".join(traceback.format_exception(failure.value))


# --- OpenAI ---

OPENAI_KEY = "sk-proj-secret-1234567890"


def openai_with(handler, api_key: str = OPENAI_KEY) -> OpenAIProvider:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenAIProvider(api_key=api_key, model="gpt-6-luna", http_client=client)


def output_text(text: str) -> dict:
    return {"type": "output_text", "text": text, "annotations": []}


def answer_message(*parts: dict) -> dict:
    return {"type": "message", "role": "assistant", "status": "completed", "content": list(parts)}


REASONING_ITEM = {"type": "reasoning", "summary": []}
GOOD_ANSWER_ITEM = answer_message(output_text('{"verdict": "correct"}'))


def openai_reply(*output: dict, status: str = "completed", **more) -> httpx.Response:
    return httpx.Response(200, json={"status": status, "output": list(output), **more})


def openai_refusal(status: int, **error: str) -> httpx.Response:
    """The reply to a request that OpenAI does not answer."""
    return httpx.Response(status, json={"error": error})


def openai_failure(handler, api_key: str = OPENAI_KEY) -> LLMError:
    with pytest.raises(LLMError) as failure:
        openai_with(handler, api_key).complete_json("system text", "user text", SCHEMA)
    return failure.value


def test_openai_sends_one_request_that_is_not_stored():
    sent_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent_requests.append(request)
        return openai_reply(GOOD_ANSWER_ITEM)

    result = openai_with(handler).complete_json("system text", "user text", SCHEMA)

    assert result == {"verdict": "correct"}
    (request,) = sent_requests
    assert request.method == "POST"
    assert str(request.url) == "https://api.openai.com/v1/responses"
    assert request.headers["Authorization"] == f"Bearer {OPENAI_KEY}"
    assert json.loads(request.content) == {
        "model": "gpt-6-luna",
        "input": [
            {"role": "system", "content": "system text"},
            {"role": "user", "content": "user text"},
        ],
        "max_output_tokens": 25_000,
        "text": {"format": {"type": "json_schema", "name": "answer", "strict": True, "schema": SCHEMA}},
        "store": False,
    }


def test_openai_gives_up_connecting_quickly_but_waits_long_for_an_answer():
    timeout = OpenAIProvider(api_key=OPENAI_KEY, model="gpt-6-luna").http_client.timeout

    assert timeout.connect == 5
    assert timeout.read == 300


@pytest.mark.parametrize(
    "output",
    [
        [REASONING_ITEM, GOOD_ANSWER_ITEM],
        [answer_message(output_text('{"verdict": '), output_text('"correct"}'))],
    ],
    ids=["reasoning first", "text in two pieces"],
)
def test_openai_reads_the_answer_from_its_output(output):
    provider = openai_with(lambda request: openai_reply(*output))

    assert provider.complete_json("s", "u", SCHEMA) == {"verdict": "correct"}


KEY_REFUSED = "OpenAI did not accept the API key. Check the setting OPENAI_API_KEY."
UNKNOWN_MODEL = (
    "OpenAI does not know the model gpt-6-luna. Check the settings CARD_LLM_MODEL and ANSWER_LLM_MODEL."
)
NO_CREDIT = (
    "Your OpenAI account has no credit left or has reached its limit. Check the billing page of OpenAI."
)
TOO_MANY = "OpenAI gets too many requests at the moment. Try again later."
UNKNOWN_FORM = "OpenAI returned a response in an unknown form."


@pytest.mark.parametrize(
    "reply, message",
    [
        (openai_refusal(401, message="Incorrect API key provided: sk-pr***90."), KEY_REFUSED),
        (openai_refusal(404, message="No such model", code="model_not_found"), UNKNOWN_MODEL),
        (openai_refusal(404, message="Not found"), "OpenAI returned an error (404): Not found"),
        (openai_refusal(429, message="Quota", type="insufficient_quota"), NO_CREDIT),
        (openai_refusal(429, message="Balance", code="credit_balance_exhausted"), NO_CREDIT),
        (openai_refusal(429, message="Slow down", type="requests", code="rate_limit_exceeded"), TOO_MANY),
        (httpx.Response(429, text="<html>Too many</html>"), TOO_MANY),
        (openai_refusal(400, message="Bad schema"), "OpenAI returned an error (400): Bad schema"),
        (openai_refusal(400, message="x" * 500), f"OpenAI returned an error (400): {'x' * 200}"),
        (httpx.Response(502, text="Bad gateway"), "OpenAI returned an error (502): Bad gateway"),
        (httpx.Response(500, json=["?"]), 'OpenAI returned an error (500): ["?"]'),
        (
            openai_reply(answer_message({"type": "refusal", "refusal": "No."})),
            "OpenAI refused to answer this request.",
        ),
        (
            # A complete answer in the text, so that only the status can refuse it.
            openai_reply(
                GOOD_ANSWER_ITEM, status="incomplete", incomplete_details={"reason": "max_output_tokens"}
            ),
            "OpenAI's answer was too long, so it was cut off.",
        ),
        (
            openai_reply(
                GOOD_ANSWER_ITEM, status="incomplete", incomplete_details={"reason": "content_filter"}
            ),
            "OpenAI did not finish its answer (content_filter).",
        ),
        (
            openai_reply(status="failed", incomplete_details=None),
            "OpenAI did not finish its answer (failed).",
        ),
        (httpx.Response(200, text="<html>"), UNKNOWN_FORM),
        (httpx.Response(200, json=[1, 2]), UNKNOWN_FORM),
        (httpx.Response(200, json={"status": "completed"}), UNKNOWN_FORM),
        (httpx.Response(200, json={"status": "completed", "output": "text"}), UNKNOWN_FORM),
        (openai_refusal(400, message="No such model", code="model_not_found"), UNKNOWN_MODEL),
        (openai_reply(answer_message({"type": "output_text"})), UNKNOWN_FORM),
        (openai_reply(answer_message({"type": "output_text", "text": None})), UNKNOWN_FORM),
        (openai_reply({"type": "message", "content": None}), UNKNOWN_FORM),
        (openai_reply("message"), UNKNOWN_FORM),
        (openai_reply(), "The model's answer was not valid JSON."),
        (openai_reply(answer_message(output_text("no"))), "The model's answer was not valid JSON."),
        (openai_reply(answer_message(output_text("[1, 2]"))), "The model's answer was not a JSON object."),
    ],
    ids=[
        "401",
        "unknown model",
        "another 404",
        "no quota",
        "no balance",
        "rate limit",
        "rate limit without JSON",
        "another status",
        "a long error",
        "an error that is not JSON",
        "an error in another form",
        "refusal",
        "cut off",
        "content filter",
        "failed",
        "reply is not JSON",
        "reply is not an object",
        "reply without output",
        "output is not a list",
        "unknown model with another status",
        "a piece without text",
        "text is null",
        "content is null",
        "an item that is not an object",
        "nothing in the output",
        "answer is not JSON",
        "answer is not an object",
    ],
)
def test_openai_says_what_went_wrong(reply, message):
    assert str(openai_failure(lambda request: reply)) == message


@pytest.mark.parametrize(
    "problem, message",
    [
        (httpx.ConnectError("refused"), "Could not reach OpenAI. Is this computer online?"),
        (httpx.ConnectTimeout("no route"), "Could not reach OpenAI. Is this computer online?"),
        (httpx.ReadTimeout("slow"), "OpenAI did not answer in time."),
        (httpx.WriteTimeout("slow"), "OpenAI did not answer in time."),
        (httpx.RemoteProtocolError("cut off"), "The connection to OpenAI broke off."),
        (httpx.ReadError("reset"), "The connection to OpenAI broke off."),
    ],
    ids=["no connection", "connecting too long", "no answer", "sending too long", "cut off", "reset"],
)
def test_openai_connection_problems_become_llm_errors(problem, message):
    assert str(openai_failure(raising(problem))) == message


def what_is_shown_of(failure: LLMError) -> str:
    """The message and the traceback, as a log would have them."""
    return "".join(traceback.format_exception(failure))


@pytest.mark.parametrize(
    "key",
    ["sk-proj-secret\nsecond-line", "sk-proj-secret ", "\u201csk-proj-secret\u201d"],
    ids=["line break", "space at the end", "curly quotes"],
)
def test_openai_key_that_can_not_be_sent_is_not_given_to_httpx(key):
    """httpx would fail on it, and write it into its error and its debug log."""
    sent_requests = []

    failure = openai_failure(sent_requests.append, api_key=key)

    assert str(failure) == KEY_REFUSED
    assert sent_requests == []
    assert "secret" not in what_is_shown_of(failure)


@pytest.mark.parametrize(
    "reply",
    [
        openai_refusal(400, message=f"Bad key: {OPENAI_KEY}"),
        # Here the key would be cut in two, which would leave its first half.
        openai_refusal(400, message="x" * 185 + OPENAI_KEY),
        httpx.Response(500, text=f"Authorization: Bearer {OPENAI_KEY}"),
        openai_refusal(401, message=f"Incorrect API key provided: {OPENAI_KEY}"),
    ],
    ids=["in the message", "where the message is cut", "in a reply that is not JSON", "with a 401"],
)
def test_openai_key_is_never_shown(reply):
    failure = openai_failure(lambda request: reply)

    assert "sk-proj" not in what_is_shown_of(failure)


@pytest.mark.parametrize("schema", APP_SCHEMAS.values(), ids=APP_SCHEMAS.keys())
def test_every_answer_form_of_the_app_is_strict_enough_for_openai(schema):
    """OpenAI's strict form: an object at the root, and objects that list all they have and allow no more."""
    assert schema["type"] == "object"
    objects = [part for part in schema_parts(schema) if part.get("type") == "object"]
    for part in objects:
        assert part["required"] == list(part["properties"])
        assert part["additionalProperties"] is False


def counting_openai(reply: httpx.Response) -> tuple[OpenAIProvider, Counted]:
    counted = Counted()
    client = httpx.Client(transport=httpx.MockTransport(lambda request: reply))
    provider = OpenAIProvider(
        api_key=OPENAI_KEY, model="gpt-6-luna", http_client=client, count_tokens=counted
    )
    return provider, counted


OPENAI_USAGE = {
    "input_tokens": 900,
    "input_tokens_details": {"cached_tokens": 800},
    "output_tokens": 70,
    "output_tokens_details": {"reasoning_tokens": 60},
    "total_tokens": 970,
}


def test_openai_counts_its_numbers_without_adding_their_details():
    provider, counted = counting_openai(openai_reply(GOOD_ANSWER_ITEM, usage=OPENAI_USAGE))

    provider.complete_json("s", "u", SCHEMA)

    assert counted == [(900, 70)]


def test_openai_counts_an_answer_that_was_cut_off():
    reply = openai_reply(
        status="incomplete", incomplete_details={"reason": "max_output_tokens"}, usage=OPENAI_USAGE
    )
    provider, counted = counting_openai(reply)

    with pytest.raises(LLMError, match="cut off"):
        provider.complete_json("s", "u", SCHEMA)

    assert counted == [(900, 70)]


@pytest.mark.parametrize(
    "more",
    [
        {},
        {"usage": None},
        {"usage": "many"},
        {"usage": [900, 70]},
        {"usage": {"input_tokens": None, "output_tokens": "70"}},
    ],
    ids=["missing", "null", "a text", "a list", "numbers of another type"],
)
def test_openai_answer_comes_whatever_its_usage_is(more):
    provider, counted = counting_openai(openai_reply(GOOD_ANSWER_ITEM, **more))

    assert provider.complete_json("s", "u", SCHEMA) == {"verdict": "correct"}
    assert counted == [(0, 0)]


def test_openai_counts_nothing_when_it_does_not_answer():
    provider, counted = counting_openai(openai_refusal(429, message="Slow down"))

    with pytest.raises(LLMError):
        provider.complete_json("s", "u", SCHEMA)

    assert counted == []


# --- Tokens ---


@pytest.mark.parametrize(
    "value, number",
    [(1200, 1200), (0, 0), (None, 0), ("12", 0), (12.5, 0), (True, 0), (-5, 0), ([1], 0)],
)
def test_token_number_takes_only_a_whole_number(value, number):
    assert token_number(value) == number


@pytest.mark.parametrize(
    "changes", [{}, CLAUDE_FOR_BOTH, OPENAI_FOR_BOTH], ids=["Ollama", "Claude", "OpenAI"]
)
@pytest.mark.parametrize("get_model", [get_card_maker, get_answer_checker])
def test_a_real_provider_gets_the_counter(changes, get_model):
    counted = Counted()

    assert get_model(llm_settings(**changes), counted).count_tokens is counted


# --- The two roles and FakeProvider ---


@pytest.mark.parametrize(
    "changes, card_maker_class, answer_checker_class",
    [
        ({}, OllamaProvider, OllamaProvider),
        (CLAUDE_FOR_BOTH, AnthropicProvider, AnthropicProvider),
        (CLAUDE_MAKES_CARDS, AnthropicProvider, OllamaProvider),
        (CLAUDE_CHECKS_ANSWERS, OllamaProvider, AnthropicProvider),
        (OPENAI_FOR_BOTH, OpenAIProvider, OpenAIProvider),
        (OPENAI_MAKES_CARDS, OpenAIProvider, OllamaProvider),
        (OPENAI_CHECKS_ANSWERS, OllamaProvider, OpenAIProvider),
        (CLAUDE_MAKES_CARDS | OPENAI_CHECKS_ANSWERS, AnthropicProvider, OpenAIProvider),
        (OPENAI_MAKES_CARDS | CLAUDE_CHECKS_ANSWERS, OpenAIProvider, AnthropicProvider),
    ],
    ids=[
        "Ollama",
        "Claude",
        "Claude makes",
        "Claude checks",
        "OpenAI",
        "OpenAI makes",
        "OpenAI checks",
        "Claude and OpenAI",
        "OpenAI and Claude",
    ],
)
def test_each_role_gets_its_own_provider(changes, card_maker_class, answer_checker_class):
    settings = llm_settings(**changes)

    assert isinstance(get_card_maker(settings), card_maker_class)
    assert isinstance(get_answer_checker(settings), answer_checker_class)


def test_two_ollama_models_are_asked_at_the_same_address():
    settings = llm_settings(card_llm_model="qwen3.5:9b")

    card_maker, answer_checker = get_card_maker(settings), get_answer_checker(settings)

    assert (card_maker.model, answer_checker.model) == ("qwen3.5:9b", "gemma4:12b")
    assert card_maker.base_url == answer_checker.base_url == "http://ollama.test:11434"


def test_two_claude_models_use_the_same_key():
    settings = llm_settings(**CLAUDE_FOR_BOTH | {"card_llm_model": "claude-opus-5-6"})

    card_maker, answer_checker = get_card_maker(settings), get_answer_checker(settings)

    assert (card_maker.model, answer_checker.model) == ("claude-opus-5-6", "claude-haiku-5-5")
    assert card_maker.client.api_key == answer_checker.client.api_key == "secret-key"


def test_claude_and_openai_get_their_own_keys_and_models():
    settings = llm_settings(**CLAUDE_MAKES_CARDS | OPENAI_CHECKS_ANSWERS)

    card_maker, answer_checker = get_card_maker(settings), get_answer_checker(settings)

    assert (card_maker.api_key, card_maker.model) == ("secret-key", "claude-haiku-5-5")
    assert (answer_checker.api_key, answer_checker.model) == ("openai-secret-key", "gpt-6-luna")


@pytest.mark.parametrize("get_model", [get_card_maker, get_answer_checker])
def test_a_bad_ollama_address_names_its_setting(get_model):
    # An address without http:// fails before anything is sent.
    settings = llm_settings(ollama_url="ollama.test:11434")

    with pytest.raises(LLMError, match=r"Check the setting OLLAMA_URL\.$"):
        get_model(settings).complete_json("s", "u", SCHEMA)


def test_fake_provider_returns_responses_in_order_and_records_calls():
    provider = FakeProvider([{"n": 1}, LLMError("down")])

    assert provider.complete_json("s", "u", SCHEMA) == {"n": 1}
    with pytest.raises(LLMError, match="down"):
        provider.complete_json("s2", "u2", SCHEMA)
    with pytest.raises(LLMError, match="no responses left"):
        provider.complete_json("s3", "u3", SCHEMA)
    assert [call.user for call in provider.calls] == ["u", "u2", "u3"]
