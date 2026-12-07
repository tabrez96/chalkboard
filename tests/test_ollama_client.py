import json

import httpx
import pytest

from chalkboard.ai import HealthState, OllamaConfig
from chalkboard.ai.base import (
    DeadlinePassed,
    ModelMissing,
    OllamaError,
    OllamaTimeout,
    OllamaUnreachable,
)
from chalkboard.ai.ollama import (
    CONTEXT_TOKENS,
    GENERATE_MAX_TOKENS,
    TOO_SLOW,
    OllamaClient,
)

CONFIG = OllamaConfig("http://ollama.test:11434", "qwen3-embedding:0.6b", "qwen3.5:9b")


def make(handler, config=CONFIG):
    return OllamaClient(config, transport=httpx.MockTransport(handler))


def chat_answer(content):
    return httpx.Response(
        200, json={"message": {"role": "assistant", "content": content}}
    )


def tags(*names):
    return httpx.Response(
        200, json={"models": [{"name": n, "model": n} for n in names]}
    )


def test_chat_returns_content():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return chat_answer("hello")

    messages = [{"role": "user", "content": "hi"}]
    assert make(handler).chat(messages) == "hello"
    assert seen[0]["model"] == "qwen3.5:9b"
    assert seen[0]["stream"] is False
    assert seen[0]["messages"] == messages


def test_generate_sends_schema_and_parses_json():
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return chat_answer('{"n": 3}')

    assert make(handler).generate("count", schema) == {"n": 3}
    assert seen[0]["format"] == schema
    assert seen[0]["messages"] == [{"role": "user", "content": "count"}]


@pytest.mark.parametrize("content", ["not json", "[1, 2]"])
def test_generate_bad_json_raises(content):
    with pytest.raises(OllamaError):
        make(lambda r: chat_answer(content)).generate("x", {})


def test_chat_unreadable_answer_raises():
    with pytest.raises(OllamaError):
        make(lambda r: httpx.Response(200, json={"oops": 1})).chat([])
    with pytest.raises(OllamaError):
        make(lambda r: httpx.Response(200, text="<html>")).chat([])


def test_embed_sends_dimensions():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": [[0.0] * 1024, [1.0] * 1024]})

    vectors = make(handler).embed(["a", "b"])
    assert len(vectors) == 2 and len(vectors[0]) == 1024
    assert seen[0] == {
        "model": "qwen3-embedding:0.6b",
        "input": ["a", "b"],
        "dimensions": 1024,
    }


@pytest.mark.parametrize("embeddings", [[[0.0] * 512], [[0.0] * 1024] * 2, None])
def test_embed_wrong_shape_raises(embeddings):
    with pytest.raises(OllamaError):
        make(lambda r: httpx.Response(200, json={"embeddings": embeddings})).embed(
            ["a"]
        )


def test_embed_empty_makes_no_request():
    def handler(request):
        raise AssertionError("no request expected")

    assert make(handler).embed([]) == []


def test_unreachable_raises():
    def handler(request):
        raise httpx.ConnectError("down")

    with pytest.raises(OllamaUnreachable):
        make(handler).chat([])


def test_model_not_found_raises_model_missing():
    error = {"error": 'model "qwen3.5:9b" not found, try pulling it first'}
    with pytest.raises(ModelMissing) as info:
        make(lambda r: httpx.Response(404, json=error)).chat([])
    assert info.value.model == "qwen3.5:9b"


def test_server_error_raises():
    with pytest.raises(OllamaError, match="500"):
        make(lambda r: httpx.Response(500, json={"error": "boom"})).chat([])
    with pytest.raises(OllamaError, match="404"):
        make(lambda r: httpx.Response(404, text="nope")).chat([])


def test_health_ok():
    health = make(lambda r: tags("qwen3-embedding:0.6b", "qwen3.5:9b")).health()
    assert health.state is HealthState.OK
    assert isinstance(health.seconds, float)


def test_health_model_missing():
    health = make(lambda r: tags("qwen3.5:9b")).health()
    assert health.state is HealthState.MODEL_MISSING
    assert health.missing == ("qwen3-embedding:0.6b",)
    assert health.pull_commands == ["ollama pull qwen3-embedding:0.6b"]


def test_health_same_model_reported_once():
    config = OllamaConfig(CONFIG.url, "same:1b", "same:1b")
    assert make(lambda r: tags(), config).health().missing == ("same:1b",)


def test_health_untagged_name_matches_latest():
    config = OllamaConfig(CONFIG.url, "qwen3-embedding", "qwen3.5:9b")
    ok = make(lambda r: tags("qwen3-embedding:latest", "qwen3.5:9b"), config).health()
    assert ok.state is HealthState.OK
    other = make(lambda r: tags("qwen3-embedding:0.6b", "qwen3.5:9b"), config).health()
    assert other.missing == ("qwen3-embedding",)


def test_health_registry_port_is_not_a_tag():
    name = "registry.local:5000/acme/embed"
    config = OllamaConfig(CONFIG.url, name, "qwen3.5:9b")
    ok = make(lambda r: tags(f"{name}:latest", "qwen3.5:9b"), config).health()
    assert ok.state is HealthState.OK


def test_health_unreachable():
    def down(request):
        raise httpx.ConnectError("down")

    assert make(down).health().state is HealthState.UNREACHABLE
    assert make(lambda r: httpx.Response(500)).health().state is HealthState.UNREACHABLE
    html = make(lambda r: httpx.Response(200, text="<html>")).health()
    assert html.state is HealthState.UNREACHABLE


def test_health_undecodable_body_is_unreachable():
    def garbled(request):
        return httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, content=b"not gzip data"
        )

    assert make(garbled).health().state is HealthState.UNREACHABLE


def test_health_malformed_model_list_is_unreachable():
    for models in (1, "qwen3.5:9b", {"name": "x"}):
        client = make(lambda r, m=models: httpx.Response(200, json={"models": m}))
        assert client.health().state is HealthState.UNREACHABLE


def test_health_empty_model_list_reports_missing():
    health = make(lambda r: tags()).health()
    assert health.state is HealthState.MODEL_MISSING
    assert health.missing == ("qwen3-embedding:0.6b", "qwen3.5:9b")


def test_read_timeout_raises_ollama_timeout():
    def handler(request):
        raise httpx.ReadTimeout("x")

    with pytest.raises(OllamaTimeout, match=TOO_SLOW) as info:
        make(handler).chat([])
    assert not isinstance(info.value, OllamaUnreachable)


def test_connect_timeout_is_unreachable():
    def handler(request):
        raise httpx.ConnectTimeout("x")

    with pytest.raises(OllamaUnreachable):
        make(handler).embed(["a"])


def test_embed_uses_short_timeout():
    reads = []

    def handler(request):
        reads.append(request.extensions["timeout"]["read"])
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.0] * 1024]})
        return chat_answer("hi")

    client = make(handler)
    client.embed(["a"])
    client.chat([])
    assert reads == [120.0, 600.0]


def test_generate_turns_thinking_off_and_caps_tokens():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return chat_answer("{}")

    make(handler).generate("x", {"type": "object"})
    assert seen[0]["think"] is False
    assert seen[0]["options"]["num_predict"] == GENERATE_MAX_TOKENS


def test_generate_sends_context_and_token_cap():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["options"])
        return chat_answer("{}")

    client = make(handler)
    client.generate("x", {"type": "object"})
    client.generate("x", {"type": "object"}, max_tokens=100)
    assert seen[0]["num_predict"] == GENERATE_MAX_TOKENS
    assert seen[0]["num_ctx"] == CONTEXT_TOKENS
    assert seen[1]["num_predict"] == 100
    assert seen[1]["num_ctx"] == CONTEXT_TOKENS


def test_chat_turns_thinking_off():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return chat_answer("hi")

    make(handler).chat([{"role": "user", "content": "hi"}])
    assert seen[0]["think"] is False
    assert "options" not in seen[0]


def test_think_rejected_retries_without_it():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            return httpx.Response(
                400, json={"error": "model does not support thinking"}
            )
        return chat_answer("hi")

    client = make(handler)
    assert client.chat([]) == "hi"
    assert client.chat([]) == "hi"
    assert len(seen) == 3
    assert "think" in seen[0]
    assert "think" not in seen[1]
    assert "think" not in seen[2]


def test_other_400_is_not_retried():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(400, json={"error": "bad request"})

    with pytest.raises(OllamaError):
        make(handler).chat([])
    assert len(seen) == 1


def read_timeouts(limit, calls):
    """Run `calls` against a client with the given time limit; return the read timeout of each request."""
    reads = []

    def handler(request):
        reads.append(request.extensions["timeout"]["read"])
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.0] * 1024]})
        return chat_answer("ok")

    client = make(handler)
    if limit is not None:
        client.limit_time(limit)
    calls(client)
    return reads


def test_time_limit_shortens_timeout():
    (read,) = read_timeouts(30, lambda c: c.chat([]))
    assert 0 < read <= 30


def test_time_limit_keeps_normal_timeout_when_far_away():
    def calls(client):
        client.chat([])
        client.embed(["a"])

    assert read_timeouts(10_000, calls) == [600.0, 120.0]


def test_passed_time_limit_sends_nothing():
    seen = []
    client = make(lambda request: seen.append(request) or chat_answer("{}"))
    client.limit_time(-1)
    with pytest.raises(DeadlinePassed):
        client.generate("p", {})
    assert seen == []


def test_timeout_under_time_limit_is_deadline_passed():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    client = make(handler)
    client.limit_time(30)
    with pytest.raises(DeadlinePassed) as info:
        client.chat([])
    assert isinstance(info.value, OllamaTimeout)


def test_timeout_without_limit_stays_too_slow():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(OllamaTimeout) as info:
        make(handler).chat([])
    assert type(info.value) is OllamaTimeout
