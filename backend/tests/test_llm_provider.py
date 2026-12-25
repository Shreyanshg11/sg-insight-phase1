import pytest

from app.engines import ai_engine, llm_client
from app.engines.ollama_client import OLLAMA_MODEL, OllamaError


def test_ollama_is_the_only_default_provider(monkeypatch):
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    assert llm_client.resolve_provider() == "ollama"
    assert llm_client.active_model() == OLLAMA_MODEL
    assert llm_client.label() == "local Ollama"
    assert llm_client.local_prefix() == "Local "


@pytest.mark.parametrize("provider", ["auto", "legacy-provider", "openai", "unknown"])
def test_removed_or_invalid_provider_fails_explicitly(monkeypatch, provider):
    monkeypatch.setenv("AI_PROVIDER", provider)
    with pytest.raises(OllamaError, match="only supports 'ollama'"):
        llm_client.resolve_provider()


@pytest.mark.asyncio
async def test_chat_forwards_only_to_ollama(monkeypatch):
    calls = []

    async def fake_chat(messages, **kwargs):
        calls.append((messages, kwargs))
        return {"message": {"content": "ok"}}

    monkeypatch.delenv("AI_PROVIDER", raising=False)
    monkeypatch.setattr("app.engines.ollama_client.ollama_chat", fake_chat)
    response = await llm_client.chat([{"role": "user", "content": "hello"}], json_mode=True, max_tokens=20)
    assert response["message"]["content"] == "ok"
    assert calls == [([{"role": "user", "content": "hello"}], {
        "tools": None, "json_mode": True, "temperature": 0.2, "max_tokens": 20,
    })]


@pytest.mark.asyncio
async def test_provider_status_reports_misconfiguration_without_fallback(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "removed-provider")
    result = await llm_client.provider_status(lambda: pytest.fail("must not call a fallback provider"))
    assert result["status"] == "misconfigured"
    assert result["provider"] == "ollama"
    assert "ollama" in result["message"].lower()


def test_ai_features_report_the_configured_local_model():
    assert ai_engine.active_model() == OLLAMA_MODEL


# ====================================================================== Cloudflare Workers AI provider (mocked HTTP only)
import asyncio
import json
import logging

import httpx
import pandas as pd

from app.engines import cloudflare_client, copilot_engine
from app.engines.cloudflare_client import CloudflareError, convert_messages
from app.engines.ollama_client import OllamaTimeout

REAL_ASYNC_CLIENT = httpx.AsyncClient          # captured once: mock_http patches the shared httpx module attribute
SECRET = "cf-secret-token-123"
ACCOUNT = "0123456789abcdef0123456789abcdef"      # fake 32-hex account id (the real format is now validated)
URL = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/ai/v1/chat/completions"


@pytest.fixture
def cf(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "cloudflare")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", ACCOUNT)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", SECRET)
    monkeypatch.delenv("CLOUDFLARE_AI_MODEL", raising=False)
    monkeypatch.delenv("CLOUDFLARE_AI_TIMEOUT", raising=False)

    async def no_sleep(_s):
        return None
    monkeypatch.setattr(cloudflare_client.asyncio, "sleep", no_sleep)

    async def no_ollama(*a, **k):
        pytest.fail("Ollama must not be called when AI_PROVIDER=cloudflare")
    monkeypatch.setattr("app.engines.ollama_client.ollama_chat", no_ollama)


def mock_http(monkeypatch, responses):
    """`responses`: list of httpx.Response or callables(request) -> Response, used in order. Returns the captured requests."""
    seen, queue = [], list(responses)
    real = REAL_ASYNC_CLIENT

    def handler(request):
        seen.append(request)
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item(request) if callable(item) else item

    monkeypatch.setattr(cloudflare_client.httpx, "AsyncClient",
                        lambda *a, **k: real(*a, **{**k, "transport": httpx.MockTransport(handler)}))
    return seen


def completion(content="ok", tool_calls=None, finish="stop", **extra):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return httpx.Response(200, json={"choices": [{"index": 0, "message": message, "finish_reason": finish}], **extra})


def cf_tool_call(call_id, name, arguments):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


# ---------------------------------------------------------------- provider selection
def test_cloudflare_is_selected_only_by_ai_provider(cf, monkeypatch):
    assert llm_client.resolve_provider() == "cloudflare"
    assert llm_client.active_model() == "@cf/google/gemma-4-26b-a4b-it"
    assert llm_client.label() == "Cloudflare Workers AI" and llm_client.local_prefix() == "Cloudflare "
    assert llm_client.timeout_seconds() == cloudflare_client.DEFAULT_TIMEOUT
    monkeypatch.setenv("CLOUDFLARE_AI_MODEL", "@cf/test/model")
    monkeypatch.setenv("CLOUDFLARE_AI_TIMEOUT", "12.5")
    assert llm_client.active_model() == "@cf/test/model" and llm_client.timeout_seconds() == 12.5
    monkeypatch.setenv("CLOUDFLARE_AI_TIMEOUT", "garbage")
    assert llm_client.timeout_seconds() == cloudflare_client.DEFAULT_TIMEOUT


def test_unknown_provider_error_now_names_both_supported_providers(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "openai")
    with pytest.raises(OllamaError, match="only supports 'ollama'.*'cloudflare'"):
        llm_client.resolve_provider()


# ---------------------------------------------------------------- normal chat / JSON mode
@pytest.mark.asyncio
async def test_normal_chat_request_and_response_normalization(cf, monkeypatch):
    seen = mock_http(monkeypatch, [completion("hello", usage={"prompt_tokens": 11, "completion_tokens": 3})])
    out = await llm_client.chat([{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}],
                                temperature=0.1, max_tokens=50)
    request = seen[0]
    assert str(request.url) == URL and request.headers["authorization"] == f"Bearer {SECRET}"
    body = json.loads(request.content)
    assert body["model"] == "@cf/google/gemma-4-26b-a4b-it" and body["temperature"] == 0.1
    assert body["max_tokens"] == 50 and body["stream"] is False
    assert body["messages"] == [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]
    assert "tools" not in body and "response_format" not in body and "tool_choice" not in body
    assert out == {"message": {"role": "assistant", "content": "hello"}, "done_reason": "stop", "finish_reason": "stop",
                   "prompt_eval_count": 11, "eval_count": 3}


@pytest.mark.asyncio
async def test_json_mode_sets_response_format_and_returns_text_content(cf, monkeypatch):
    seen = mock_http(monkeypatch, [completion('{"a": 1}'), completion({"a": 2})])   # second: provider returns a parsed object
    first = await llm_client.chat([{"role": "user", "content": "x"}], json_mode=True)
    assert json.loads(seen[0].content)["response_format"] == {"type": "json_object"}
    assert json.loads(first["message"]["content"]) == {"a": 1}
    second = await llm_client.chat([{"role": "user", "content": "x"}], json_mode=True)
    assert json.loads(second["message"]["content"]) == {"a": 2}          # always a string for consumers' json parsing


# ---------------------------------------------------------------- tool calls
TOOLS = [{"type": "function", "function": {"name": "get_stats", "description": "d", "parameters": {"type": "object", "properties": {}}}}]


@pytest.mark.asyncio
async def test_tool_calls_are_normalized_to_the_ollama_contract(cf, monkeypatch):
    calls = [cf_tool_call("call_abc", "get_stats", '{"column": "revenue", "n": 3}'), cf_tool_call("call_def", "get_stats", "{}")]
    seen = mock_http(monkeypatch, [completion(None, calls, finish="tool_calls")])
    out = await llm_client.chat([{"role": "user", "content": "go"}], tools=TOOLS, tool_choice="auto")
    body = json.loads(seen[0].content)
    assert body["tools"] == TOOLS and body["tool_choice"] == "auto"
    message = out["message"]
    assert message["content"] == ""                                       # never None: consumers call .strip()
    assert message["tool_calls"] == [
        {"id": "call_abc", "function": {"name": "get_stats", "arguments": {"column": "revenue", "n": 3}}},
        {"id": "call_def", "function": {"name": "get_stats", "arguments": {}}}]
    assert out["done_reason"] == "tool_calls"


@pytest.mark.asyncio
async def test_invalid_tool_arguments_become_an_empty_dict_instead_of_crashing(cf, monkeypatch):
    mock_http(monkeypatch, [completion("", [cf_tool_call("c1", "get_stats", "{not json"), cf_tool_call("c2", "get_stats", "[1]")])])
    out = await llm_client.chat([{"role": "user", "content": "go"}], tools=TOOLS)
    assert [c["function"]["arguments"] for c in out["message"]["tool_calls"]] == [{}, {}]


@pytest.mark.asyncio
async def test_tool_choice_is_not_sent_without_tools_and_never_reaches_ollama(cf, monkeypatch):
    seen = mock_http(monkeypatch, [completion("ok")])
    await llm_client.chat([{"role": "user", "content": "x"}], tool_choice="auto")
    assert "tool_choice" not in json.loads(seen[0].content)
    monkeypatch.setenv("AI_PROVIDER", "ollama")
    captured = {}

    async def fake_ollama(messages, **kwargs):
        captured.update(kwargs)
        return {"message": {"content": "ok"}}
    monkeypatch.setattr("app.engines.ollama_client.ollama_chat", fake_ollama)
    await llm_client.chat([{"role": "user", "content": "x"}], tools=TOOLS, tool_choice="auto")
    assert "tool_choice" not in captured


# ---------------------------------------------------------------- history conversion
def test_multi_round_history_is_converted_to_valid_openai_messages():
    history = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "", "tool_calls": [                   # id kept from the first response
            {"id": "call_a", "function": {"name": "t1", "arguments": {"x": 1}}},
            {"function": {"name": "t2", "arguments": {"y": 2}}}]},             # id missing -> generated
        {"role": "tool", "content": '{"r": 1}'},                              # SG-Insight tool results carry no id
        {"role": "tool", "content": {"r": 2}},                                 # non-string content
        {"role": "assistant", "content": "thinking", "tool_calls": [{"function": {"name": "t3", "arguments": '{"z": 3}'}}]},
        {"role": "tool", "content": "done"},
        {"role": "user", "content": "thanks"},
    ]
    out = convert_messages(history)
    first, second = out[2], out[5]
    assert first["content"] == "" and first["tool_calls"][0] == {
        "id": "call_a", "type": "function", "function": {"name": "t1", "arguments": '{"x": 1}'}}
    generated = first["tool_calls"][1]["id"]
    assert generated and generated != "call_a" and first["tool_calls"][1]["function"]["arguments"] == '{"y": 2}'
    assert out[3] == {"role": "tool", "tool_call_id": "call_a", "content": '{"r": 1}'}
    assert out[4] == {"role": "tool", "tool_call_id": generated, "content": '{"r": 2}'}
    assert second["content"] == "thinking" and second["tool_calls"][0]["function"]["arguments"] == '{"z": 3}'
    assert out[6] == {"role": "tool", "tool_call_id": second["tool_calls"][0]["id"], "content": "done"}
    ids = [c["id"] for m in out if m.get("tool_calls") for c in m["tool_calls"]]
    assert len(ids) == len(set(ids)) == 3 and out[7] == {"role": "user", "content": "thanks"}


def test_duplicate_ids_orphan_tool_results_and_bad_arguments_are_handled_safely():
    out = convert_messages([
        {"role": "tool", "content": "stray"},                                  # no call to attach to
        {"role": "assistant", "tool_calls": [{"id": "same", "function": {"name": "a", "arguments": "oops"}},
                                             {"id": "same", "function": {"name": "b", "arguments": None}}]},
        {"role": "tool", "content": "1", "tool_call_id": "same"},
        {"role": "tool", "content": "2"},
        {"role": "tool", "content": "3"},                                      # more results than calls
        {"role": "weird", "content": None},
    ])
    assert out[0] == {"role": "user", "content": "Tool result: stray"}
    calls = out[1]["tool_calls"]
    assert calls[0]["id"] == "same" and calls[1]["id"] != "same" and out[1]["content"] == ""
    assert [c["function"]["arguments"] for c in calls] == ["{}", "{}"]
    assert [m["tool_call_id"] for m in out[2:4]] == [calls[0]["id"], calls[1]["id"]]
    assert out[4]["role"] == "user" and out[5] == {"role": "user", "content": ""}


@pytest.mark.asyncio
async def test_two_round_tool_conversation_round_trips_through_the_adapter(cf, monkeypatch):
    seen = mock_http(monkeypatch, [completion("", [cf_tool_call("call_1", "get_stats", '{"column": "a"}')], "tool_calls"),
                                   completion("final answer")])
    messages = [{"role": "user", "content": "go"}]
    first = await llm_client.chat(messages, tools=TOOLS)
    messages.append(first["message"])                                          # exactly what Copilot / Report Builder do
    messages.append({"role": "tool", "content": '{"mean": 5}'})
    second = await llm_client.chat(messages, tools=TOOLS)
    sent = json.loads(seen[1].content)["messages"]
    assert sent[1] == {"role": "assistant", "content": "", "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "get_stats", "arguments": '{"column": "a"}'}}]}
    assert sent[2] == {"role": "tool", "tool_call_id": "call_1", "content": '{"mean": 5}'}
    assert second["message"]["content"] == "final answer"


# ---------------------------------------------------------------- credentials, HTTP errors, timeouts, malformed responses
@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"])
async def test_missing_credentials_fail_clearly_without_any_request(cf, monkeypatch, missing):
    seen = mock_http(monkeypatch, [completion("never")])
    monkeypatch.delenv(missing)
    with pytest.raises(OllamaError, match="credentials are not configured"):
        await llm_client.chat([{"role": "user", "content": "x"}])
    assert seen == []
    status = await llm_client.provider_status(lambda: pytest.fail("Ollama status must not be used"))
    assert status["provider"] == "cloudflare" and status["status"] == "misconfigured" and status["connected"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code,body,expected", [
    (401, {"errors": [{"code": 10000, "message": f"bad token {SECRET}"}]}, "rejected the credentials"),
    (403, {}, "rejected the credentials"),
    (404, {}, "could not find the account or model"),
    (429, {}, "rate limit"),
    (429, {"errors": [{"code": 3036, "message": f"quota {SECRET}"}]}, "daily free allocation"),
    (400, {"errors": [{"code": 3021, "message": "x"}]}, "rate limit"),
    (500, {"errors": [{"code": 1, "message": f"oops {SECRET}"}]}, "HTTP 500"),
])
async def test_http_errors_are_mapped_and_never_leak_the_token(cf, monkeypatch, caplog, status_code, body, expected):
    mock_http(monkeypatch, [httpx.Response(status_code, json=body)])
    with caplog.at_level(logging.DEBUG), pytest.raises(OllamaError) as caught:
        await llm_client.chat([{"role": "user", "content": "x"}])
    assert expected in str(caught.value)
    assert SECRET not in str(caught.value) and SECRET not in repr(caught.value) and SECRET not in caplog.text
    assert caught.value.__cause__ is None and caught.value.__context__ is None   # no chained httpx error carrying the URL


@pytest.mark.asyncio
async def test_transient_gateway_error_and_connection_error_are_retried_once(cf, monkeypatch):
    seen = mock_http(monkeypatch, [httpx.Response(503), completion("recovered")])
    assert (await llm_client.chat([{"role": "user", "content": "x"}]))["message"]["content"] == "recovered" and len(seen) == 2
    seen = mock_http(monkeypatch, [httpx.ConnectError("down"), httpx.ConnectError("down")])
    with pytest.raises(CloudflareError, match="Cannot connect"):
        await llm_client.chat([{"role": "user", "content": "x"}])
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_timeout_uses_the_existing_timeout_class_and_configured_limit(cf, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_AI_TIMEOUT", "7")
    mock_http(monkeypatch, [httpx.ReadTimeout("slow")])
    with pytest.raises(OllamaTimeout, match="timed out after 7 seconds"):
        await llm_client.chat([{"role": "user", "content": "x"}])


@pytest.mark.asyncio
@pytest.mark.parametrize("response,expected", [
    (httpx.Response(200, content=b"<html>not json</html>"), "invalid JSON"),
    (httpx.Response(200, json=["not", "an", "object"]), "unexpected response"),
    (httpx.Response(200, json={}), "missing the message object"),
    (httpx.Response(200, json={"choices": []}), "missing the message object"),
    (httpx.Response(200, json={"choices": [{"message": "text"}]}), "missing the message object"),
    (httpx.Response(200, json={"success": False, "errors": [{"code": 3036, "message": "x"}]}), "daily free allocation"),
])
async def test_malformed_responses_raise_a_safe_ollama_compatible_error(cf, monkeypatch, response, expected):
    mock_http(monkeypatch, [response])
    with pytest.raises(OllamaError, match=expected):
        await llm_client.chat([{"role": "user", "content": "x"}])


# ---------------------------------------------------------------- status
@pytest.mark.asyncio
async def test_cloudflare_status_is_not_reported_as_ollama_and_makes_no_network_call(cf, monkeypatch):
    seen = mock_http(monkeypatch, [completion("never")])
    result = await llm_client.provider_status(lambda: pytest.fail("Ollama status must not be used"))
    assert result["provider"] == "cloudflare" and result["status"] == "configured"
    assert result["model"] == llm_client.active_model() and "ollama" not in json.dumps(result).lower()
    assert SECRET not in json.dumps(result) and seen == []


# ---------------------------------------------------------------- array content must never reach the endpoint (error 5006)
ARRAY_ERROR_5006 = {"success": False, "errors": [{"code": 5006, "message":
    "AiError: Bad input: Type mismatch of '/messages/{i}/content', 'array' not in 'string'"}]}


def strict_cloudflare(monkeypatch, then):
    """Mock endpoint that behaves like the real one for this bug: any non-string message content -> HTTP 400 / error 5006.
    `then` is the list of successful responses used afterwards. Returns the captured requests."""
    def validate(request):
        for index, message in enumerate(json.loads(request.content)["messages"]):
            if not isinstance(message.get("content"), str):
                body = json.loads(json.dumps(ARRAY_ERROR_5006).replace("{i}", str(index)))
                return httpx.Response(400, json=body)
        return then.pop(0) if len(then) > 1 else then[0]
    return mock_http(monkeypatch, [validate])


@pytest.mark.parametrize("value,expected", [
    (None, ""), ("plain", "plain"), ("", ""),
    ([{"type": "text", "text": "hello"}, {"type": "text", "text": "world"}], "hello\nworld"),
    ([{"type": "input_text", "text": "a"}, "b", {"text": "c"}], "a\nb\nc"),
    ({"type": "text", "text": "single block"}, "single block"),
    ({"a": 1}, '{"a": 1}'),
    ([1, 2, 3], "[1, 2, 3]"),                                              # a list RESULT stays JSON, not flattened
    ([{"type": "image_url", "image_url": {"url": "x"}}], '[{"type": "image_url", "image_url": {"url": "x"}}]'),
    ([{"type": "text", "text": "ok"}, {"other": 1}], '[{"type": "text", "text": "ok"}, {"other": 1}]'),   # mixed -> JSON, nothing lost
    ([], "[]"), (5, "5"), (True, "true"),
])
def test_text_always_returns_a_plain_string(value, expected):
    assert cloudflare_client._text(value) == expected


@pytest.mark.asyncio
async def test_array_content_in_messages_0_1_2_is_sent_as_plain_strings(cf, monkeypatch):
    seen = strict_cloudflare(monkeypatch, [completion("fine")])
    out = await llm_client.chat([
        {"role": "system", "content": [{"type": "text", "text": "You are a data analyst."}]},                 # /messages/0/content
        {"role": "user", "content": [{"type": "text", "text": "What is the total"}, {"type": "text", "text": "revenue?"}]},   # /1
        {"role": "assistant", "content": {"type": "text", "text": "Checking."}},                              # /2 (dict block)
        {"role": "user", "content": [1, 2, 3]},                                                                # JSON text
    ])
    assert out["message"]["content"] == "fine"                       # the strict endpoint accepted the request
    sent = json.loads(seen[0].content)["messages"]
    assert [m["content"] for m in sent] == ["You are a data analyst.", "What is the total\nrevenue?", "Checking.", "[1, 2, 3]"]


@pytest.mark.asyncio
async def test_strict_mock_really_returns_5006_for_array_content_and_the_message_is_shown(cf, monkeypatch):
    """Guards the guard: if arrays ever leaked, the user would get Cloudflare's 5006 text (see _status_error)."""
    monkeypatch.setattr(cloudflare_client, "build_payload", lambda messages, **k: {"model": "m", "messages": messages})
    strict_cloudflare(monkeypatch, [completion("never")])
    with pytest.raises(CloudflareError, match=r"error code 5006.*/messages/1/content.*'array' not in 'string'"):
        await cloudflare_chat_raw([{"role": "system", "content": "ok"}, {"role": "user", "content": [{"type": "text", "text": "x"}]}])


async def cloudflare_chat_raw(messages):
    return await cloudflare_client.cloudflare_chat(messages)


@pytest.mark.asyncio
async def test_assistant_tool_call_then_tool_result_then_second_request_never_has_array_content(cf, monkeypatch):
    seen = strict_cloudflare(monkeypatch, [
        completion([{"type": "text", "text": ""}], [cf_tool_call("call_7", "get_stats", '{"column": "revenue"}')], "tool_calls"),
        completion("The mean is 5."),
    ])
    messages = [{"role": "system", "content": [{"type": "text", "text": "sys"}]}, {"role": "user", "content": "Mean revenue?"}]
    first = await llm_client.chat(messages, tools=TOOLS)
    assert first["message"]["content"] == "" and first["message"]["tool_calls"][0]["id"] == "call_7"
    messages.append(first["message"])
    messages.append({"role": "tool", "content": {"mean": 5.0, "rows": [1, 2, 3]}})                # dict result with a list inside
    messages.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "get_stats", "arguments": {"column": "b"}}}]})
    messages.append({"role": "tool", "content": [{"column": "b"}, {"column": "c"}]})               # list result
    second = await llm_client.chat(messages, tools=TOOLS)
    assert second["message"]["content"] == "The mean is 5."
    sent = json.loads(seen[1].content)["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "tool", "assistant", "tool"]   # order preserved
    assert all(isinstance(m["content"], str) for m in sent)
    assert sent[0]["content"] == "sys" and sent[2]["content"] == ""
    assert sent[2]["tool_calls"][0]["id"] == sent[3]["tool_call_id"] == "call_7"
    assert json.loads(sent[3]["content"]) == {"mean": 5.0, "rows": [1, 2, 3]}
    generated = sent[4]["tool_calls"][0]["id"]
    assert generated != "call_7" and sent[5]["tool_call_id"] == generated and json.loads(sent[5]["content"]) == [{"column": "b"}, {"column": "c"}]


@pytest.mark.parametrize("content", [None, "", "x", ["a"], [{"type": "text", "text": "t"}], {"k": "v"}, [[1], [2]], 3.5, b"bytes".decode()])
@pytest.mark.parametrize("role", ["system", "user", "assistant", "tool", "weird"])
def test_every_converted_message_has_string_content(role, content):
    history = [{"role": "assistant", "content": content, "tool_calls": [{"function": {"name": "t", "arguments": {}}}]},
               {"role": role, "content": content}]
    assert all(isinstance(m["content"], str) for m in convert_messages(history))


# ---------------------------------------------------------------- Cloudflare error diagnostics (_status_error)
async def _error_for(monkeypatch, response):
    mock_http(monkeypatch, [response])
    with pytest.raises(CloudflareError) as caught:
        await llm_client.chat([{"role": "user", "content": "my private prompt text"}])
    return str(caught.value)


@pytest.mark.asyncio
async def test_cloudflare_message_and_code_are_included_for_a_non_mapped_status(cf, monkeypatch):
    text = await _error_for(monkeypatch, httpx.Response(400, json={"success": False, "errors": [
        {"code": 5007, "message": "AiError: No such model @cf/bad/model or task"}]}))
    assert text == ("Cloudflare Workers AI returned HTTP 400. (Cloudflare error code 5007) "
                    "Cloudflare says: AiError: No such model @cf/bad/model or task")


@pytest.mark.asyncio
async def test_message_and_code_are_added_to_mapped_errors_too(cf, monkeypatch):
    text = await _error_for(monkeypatch, httpx.Response(429, json={"errors": [{"code": 3036, "message": "used up for today"}]}))
    assert "daily free allocation" in text and "used up for today" in text and text.count("(Cloudflare error code 3036)") == 1
    text = await _error_for(monkeypatch, httpx.Response(401, json={"errors": [{"code": 10000, "message": "Authentication error"}]}))
    assert "rejected the credentials" in text and "(Cloudflare error code 10000)" in text and "Authentication error" in text


@pytest.mark.asyncio
async def test_openai_style_error_bodies_are_parsed_too(cf, monkeypatch):
    text = await _error_for(monkeypatch, httpx.Response(422, json={"error": {"message": "messages must not be empty", "code": "invalid_request"}}))
    assert "(Cloudflare error code invalid_request)" in text and "messages must not be empty" in text
    assert "plain string problem" in await _error_for(monkeypatch, httpx.Response(400, json={"error": "plain string problem"}))
    assert "listed as text" in await _error_for(monkeypatch, httpx.Response(400, json={"errors": ["listed as text"]}))


@pytest.mark.asyncio
async def test_error_details_are_sanitized(cf, monkeypatch, caplog):
    nasty = (f"bad token {SECRET} for account {ACCOUNT}\n\tAuthorization: Bearer abc.def-ghi123 retry "
             "opaque0123456789abcdef0123456789abcdef " + "x " * 400)
    with caplog.at_level(logging.DEBUG):
        text = await _error_for(monkeypatch, httpx.Response(500, json={"errors": [{"code": 1, "message": nasty}]}))
    own_logs = " ".join(r.getMessage() for r in caplog.records if r.name != "httpx")   # httpx's own request log is outside this module
    for forbidden in (SECRET, ACCOUNT, "abc.def-ghi123", "opaque0123456789abcdef0123456789abcdef", "my private prompt text", "\n", "\t"):
        assert forbidden not in text and forbidden not in own_logs
    assert "[redacted]" in text and len(text) < 450 and text.endswith("...")


@pytest.mark.asyncio
@pytest.mark.parametrize("response", [
    httpx.Response(500, content=b"<html>Bad gateway</html>"),                       # not JSON
    httpx.Response(500, content=b'{"errors": [{"code": 1, "message": '),            # truncated JSON
    httpx.Response(500, content=b""),                                               # empty body
    httpx.Response(500, json=["a", "list"]),                                        # JSON, wrong shape
    httpx.Response(500, json={"errors": "not a list"}),
    httpx.Response(500, json={"errors": []}),
    httpx.Response(500, json={"errors": [{"code": {"nested": 1}, "message": ["not", "a", "string"]}]}),
    httpx.Response(500, json={"errors": [{"code": True, "message": None}]}),
])
async def test_malformed_error_bodies_fall_back_to_the_plain_status_message(cf, monkeypatch, response):
    assert await _error_for(monkeypatch, response) == "Cloudflare Workers AI returned HTTP 500."


@pytest.mark.asyncio
async def test_unsafe_error_code_is_dropped_but_the_message_is_kept(cf, monkeypatch):
    text = await _error_for(monkeypatch, httpx.Response(400, json={"errors": [{"code": "not a safe code!!", "message": "readable problem"}]}))
    assert text == "Cloudflare Workers AI returned HTTP 400. Cloudflare says: readable problem"


# ---------------------------------------------------------------- Ollama regression
@pytest.mark.asyncio
async def test_ollama_stays_the_default_even_when_cloudflare_credentials_exist(monkeypatch):
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", ACCOUNT)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", SECRET)
    seen = []

    async def fake_ollama(messages, **kwargs):
        seen.append(kwargs)
        return {"message": {"content": "from ollama"}}
    monkeypatch.setattr("app.engines.ollama_client.ollama_chat", fake_ollama)
    monkeypatch.setattr(cloudflare_client.httpx, "AsyncClient", lambda *a, **k: pytest.fail("Cloudflare must not be contacted"))
    assert (await llm_client.chat([{"role": "user", "content": "x"}]))["message"]["content"] == "from ollama"
    assert llm_client.label() == "local Ollama" and llm_client.local_prefix() == "Local "
    assert llm_client.active_model() == OLLAMA_MODEL and llm_client.timeout_seconds() == ollama_client_timeout()
    status = await llm_client.provider_status(lambda: asyncio.sleep(0, {"provider": "ollama", "status": "ready"}))
    assert status == {"provider": "ollama", "status": "ready"}


def ollama_client_timeout():
    from app.engines import ollama_client
    return ollama_client.OLLAMA_TIMEOUT


# ---------------------------------------------------------------- a real consumer on Cloudflare (Copilot)
def test_copilot_runs_a_tool_round_trip_on_cloudflare(cf, monkeypatch):
    df = pd.DataFrame({"revenue": [10.0, 20.5, None, 4.5]})
    seen = mock_http(monkeypatch, [
        completion("", [cf_tool_call("call_9", "get_grouped_aggregation", '{"value_column": "revenue"}')], "tool_calls"),
        completion("Done gathering."),
    ])
    out = asyncio.run(copilot_engine.send_message(df=df, goal_keywords=[], investigation_goal=None,
                                                  message="What is the total revenue?", history=[]))
    assert "35" in out["reply"] and "Total revenue" in out["reply"]
    second = json.loads(seen[1].content)["messages"]
    call_message = next(m for m in second if m["role"] == "assistant" and m.get("tool_calls"))
    tool_message = next(m for m in second if m["role"] == "tool")
    assert call_message["tool_calls"][0]["id"] == "call_9" and tool_message["tool_call_id"] == "call_9"
    assert SECRET not in json.dumps(out)


# ---------------------------------------------------------------- Copilot "Revenue by Region" through Cloudflare (multi-turn tool execution)
def six_row_sales():
    return pd.DataFrame({"Region": ["North", "South", "North", "East", "South", "East"], "Revenue": [100, 200, 150, 250, 300, 100]})


def run_copilot(message="Show total Revenue by Region"):
    return asyncio.run(copilot_engine.send_message(df=six_row_sales(), goal_keywords=[], investigation_goal=None, message=message, history=[]))


def group_call(group_by, call_id="call_1"):
    return completion("", [cf_tool_call(call_id, "get_grouped_aggregation", json.dumps({"value_column": "Revenue", "group_by": group_by}))], "tool_calls")


def assert_revenue_by_region(out):
    rows = [[c.strip() for c in line.strip("|").split(" | ")] for line in out["reply"].splitlines()
            if line.startswith("| ") and not line.startswith("| ---") and "Sum of" not in line]
    assert rows == [["South", "500", "2"], ["East", "350", "2"], ["North", "250", "2"]] and out["grounded"] is True


def test_revenue_by_region_two_step_tool_conversation_on_cloudflare(cf, monkeypatch):
    seen = strict_cloudflare(monkeypatch, [group_call(["Region"], "call_5"), completion("Done gathering.")])
    assert_revenue_by_region(run_copilot())
    second = json.loads(seen[1].content)["messages"]
    assert [m["role"] for m in second] == ["system", "user", "assistant", "tool"]
    assert second[2]["tool_calls"][0]["id"] == second[3]["tool_call_id"] == "call_5"
    assert json.loads(second[3]["content"])["grand_total"] == 1100.0


def test_cloudflare_model_repeating_the_same_call_no_longer_hits_the_tool_call_limit(cf, monkeypatch):
    seen = strict_cloudflare(monkeypatch, [group_call(["Region"])])          # the same response every time
    assert_revenue_by_region(run_copilot())
    assert len(seen) == 2


def test_cloudflare_model_sending_group_by_as_a_json_string_still_gets_its_table(cf, monkeypatch):
    seen = strict_cloudflare(monkeypatch, [group_call('["Region"]'), completion("Done.")])
    assert_revenue_by_region(run_copilot())
    assert len(seen) == 2


def test_cloudflare_case_only_column_mismatch_is_resolved_without_a_retry(cf, monkeypatch):
    seen = strict_cloudflare(monkeypatch, [group_call(["region"], "call_1"), completion("Done.")])
    assert_revenue_by_region(run_copilot())
    assert len(seen) == 2
    second = json.loads(seen[1].content)["messages"]
    assert second[3]["tool_call_id"] == "call_1" and "error" not in json.loads(second[3]["content"])


def test_cloudflare_model_gets_the_column_error_in_the_next_request_and_corrects_itself(cf, monkeypatch):
    def model(request):
        messages = json.loads(request.content)["messages"]
        last = messages[-1]
        if last["role"] == "tool" and "No column named 'Regio'" in last["content"]:
            return group_call(["Region"], "call_2")
        if last["role"] == "tool":
            return completion("Done.")
        return group_call(["Regio"], "call_1")
    seen = mock_http(monkeypatch, [model])
    assert_revenue_by_region(run_copilot())
    assert len(seen) == 3
    third = json.loads(seen[2].content)["messages"]
    assert [m["role"] for m in third] == ["system", "user", "assistant", "tool", "assistant", "tool"]
    assert third[2]["tool_calls"][0]["id"] == third[3]["tool_call_id"] == "call_1"
    assert third[4]["tool_calls"][0]["id"] == third[5]["tool_call_id"] == "call_2"
    error = json.loads(third[3]["content"])["error"]
    assert "No column named 'Regio'" in error and "'Region', 'Revenue'" in error


# ---------------------------------------------------------------- full Cloudflare history for a repeated tool call
def assert_valid_openai_history(messages):
    """Every assistant tool call is answered by exactly one tool message, in order, linked by tool_call_id; no orphan tool
    messages; every content is a string; no id is reused across the conversation."""
    seen, i = set(), 0
    while i < len(messages):
        message = messages[i]
        assert isinstance(message["content"], str)
        if message["role"] == "assistant" and message.get("tool_calls"):
            ids = [call["id"] for call in message["tool_calls"]]
            assert all(ids) and len(ids) == len(set(ids)) and not (set(ids) & seen)
            seen |= set(ids)
            following = messages[i + 1:i + 1 + len(ids)]
            assert [m["role"] for m in following] == ["tool"] * len(ids)
            assert [m["tool_call_id"] for m in following] == ids
            i += 1 + len(ids)
        else:
            assert message["role"] != "tool", "orphan tool message"
            i += 1


def multi_call_response(ids, calls):
    """One assistant response with several tool calls; `ids` entries may be None (a provider that sends no id)."""
    tool_calls = []
    for call_id, (name, arguments) in zip(ids, calls):
        entry = {"type": "function", "function": {"name": name, "arguments": arguments}}
        if call_id is not None:
            entry["id"] = call_id
        tool_calls.append(entry)
    return completion("", tool_calls, "tool_calls")


GROUPED_ARGS = json.dumps({"value_column": "Revenue", "group_by": ["Region"]})


@pytest.mark.parametrize("ids", [("call_B", "call_C", "call_D"), ("same", "same", "same"), (None, None, None)],
                         ids=["unique-ids", "duplicated-ids", "missing-ids"])
def test_repeated_call_notes_are_linked_to_the_right_tool_calls_in_the_full_history(cf, monkeypatch, ids):
    seen = strict_cloudflare(monkeypatch, [
        group_call(["Region"], "call_A"),
        multi_call_response(ids, [("get_grouped_aggregation", GROUPED_ARGS),      # repeat of step 1
                                  ("get_session_summary", "{}"),                  # a new call between two repeats
                                  ("get_grouped_aggregation", GROUPED_ARGS)]),    # repeat inside the same response
        completion("Done."),
    ])
    assert_revenue_by_region(run_copilot())
    history = json.loads(seen[2].content)["messages"]
    assert [m["role"] for m in history] == ["system", "user", "assistant", "tool", "assistant", "tool", "tool", "tool"]
    assert_valid_openai_history(history)
    first_ids = [c["id"] for c in history[2]["tool_calls"]]
    assert history[3]["tool_call_id"] == first_ids[0] == "call_A" and json.loads(history[3]["content"])["grand_total"] == 1100.0
    notes = [m for m in history[5:] if "already made" in m["content"]]
    assert [history[5]["content"].count("already made"), history[7]["content"].count("already made")] == [1, 1]
    assert len(notes) == 2 and "already made" not in history[6]["content"] and "column_names" in history[6]["content"]


def test_two_identical_calls_in_one_response_run_once_and_the_second_gets_a_linked_note(cf, monkeypatch):
    seen = strict_cloudflare(monkeypatch, [
        multi_call_response(("c1", "c2"), [("get_grouped_aggregation", GROUPED_ARGS)] * 2),
        completion("Done."),
    ])
    assert_revenue_by_region(run_copilot())
    history = json.loads(seen[1].content)["messages"]
    assert_valid_openai_history(history)
    assert [m["tool_call_id"] for m in history if m["role"] == "tool"] == ["c1", "c2"]
    assert json.loads(history[3]["content"])["grand_total"] == 1100.0 and "already made" in history[4]["content"]


def test_history_validator_catches_a_tool_message_that_is_not_linked():
    broken = [{"role": "assistant", "content": "", "tool_calls": [{"id": "a", "type": "function", "function": {"name": "t", "arguments": "{}"}}]},
              {"role": "tool", "tool_call_id": "WRONG", "content": "x"}]
    with pytest.raises(AssertionError):
        assert_valid_openai_history(broken)
    with pytest.raises(AssertionError):
        assert_valid_openai_history([{"role": "tool", "tool_call_id": "a", "content": "orphan"}])
