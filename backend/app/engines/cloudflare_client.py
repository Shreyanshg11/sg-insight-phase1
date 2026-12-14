"""Cloudflare Workers AI (OpenAI-compatible chat completions) adapter for SG-Insight.

Consumers (AI Engine, Copilot, Report Builder) speak the Ollama response contract:
    {"message": {"role", "content": str, "tool_calls": [{"id", "function": {"name", "arguments": dict}}]}, "done_reason": ...}
This module converts requests to OpenAI format and responses back, so none of them needs to change.

Credentials come ONLY from environment variables, are read at call time, and are never logged or put in an error message.
"""
import asyncio
import json
import logging
import os
import re
from typing import Any

import httpx

from app.engines.ollama_client import OllamaError, OllamaTimeout
from app.core.data_privacy import sanitize_external_messages

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "@cf/google/gemma-4-26b-a4b-it"
DEFAULT_TIMEOUT = 90.0
API_BASE = "https://api.cloudflare.com/client/v4/accounts"
CREDENTIAL_HELP = "Set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN (Workers AI permission) in the environment."


class CloudflareError(OllamaError):
    """Any Cloudflare Workers AI failure (subclass of OllamaError so existing `except OllamaError` handling applies)."""


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


def model() -> str:
    return _env("CLOUDFLARE_AI_MODEL") or DEFAULT_MODEL


def timeout_seconds() -> float:
    try:
        value = float(_env("CLOUDFLARE_AI_TIMEOUT") or DEFAULT_TIMEOUT)
    except ValueError:
        return DEFAULT_TIMEOUT
    return value if value > 0 else DEFAULT_TIMEOUT


_ACCOUNT_ID = re.compile(r"^[0-9a-fA-F]{32}$")
ACCOUNT_ID_HELP = "CLOUDFLARE_ACCOUNT_ID must be the 32-character hexadecimal account id from the Cloudflare dashboard."


def credentials_configured() -> bool:
    return bool(_env("CLOUDFLARE_ACCOUNT_ID") and _env("CLOUDFLARE_API_TOKEN"))


def account_id_valid() -> bool:
    """The id is placed in the request URL path, so anything but 32 hex characters (slashes, '?', '..') is refused."""
    return bool(_ACCOUNT_ID.match(_env("CLOUDFLARE_ACCOUNT_ID")))


def _redact(text: str) -> str:
    token = _env("CLOUDFLARE_API_TOKEN")
    return text.replace(token, "[redacted]") if token else text


# ------------------------------------------------------------------ request conversion
_TEXT_BLOCK_TYPES = ("text", "input_text", "output_text")


def _block_text(item: Any) -> str | None:
    """Plain text of one content block (a string, or {"type": "text", "text": "..."}); None when it is not a text block."""
    if isinstance(item, str):
        return item
    if isinstance(item, dict) and isinstance(item.get("text"), str) and item.get("type", "text") in _TEXT_BLOCK_TYPES:
        return item["text"]
    return None


def _text(value: Any) -> str:
    """Message content as a plain string: the endpoint rejects array content (error 5006). A list of text blocks becomes
    their joined text; any other dict/list (for example a tool result) becomes its JSON text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list) and value:
        parts = [_block_text(item) for item in value]
        if all(part is not None for part in parts):
            return "\n".join(parts)
    elif isinstance(value, dict) and _block_text(value) is not None:
        return _block_text(value)
    return json.dumps(value, default=str)


def _arguments_json(arguments: Any) -> str:
    if isinstance(arguments, dict):
        return json.dumps(arguments, default=str)
    if isinstance(arguments, str):
        try:
            if isinstance(json.loads(arguments), dict):
                return arguments
        except ValueError:
            pass
    return "{}"


def convert_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ollama-style history -> OpenAI messages. Assistant tool calls get ids (generated when missing, unique per request);
    tool results, which carry no id in SG-Insight, are paired in order with the preceding assistant's pending call ids."""
    out: list[dict[str, Any]] = []
    pending: list[str] = []
    used: set[str] = set()
    counter = 0

    def new_id() -> str:
        nonlocal counter
        while True:
            counter += 1
            candidate = f"call_{counter}"
            if candidate not in used:
                return candidate

    for message in messages or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        content = message.get("content")

        if role == "assistant":
            calls = []
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                function = call.get("function") if isinstance(call.get("function"), dict) else {}
                call_id = call.get("id") if isinstance(call.get("id"), str) and call.get("id") else None
                if call_id is None or call_id in used:
                    call_id = new_id()
                used.add(call_id)
                calls.append({"id": call_id, "type": "function",
                              "function": {"name": _text(function.get("name")), "arguments": _arguments_json(function.get("arguments"))}})
            if calls:
                pending = [c["id"] for c in calls]
                out.append({"role": "assistant", "content": _text(content), "tool_calls": calls})
            else:
                out.append({"role": "assistant", "content": _text(content)})

        elif role == "tool":
            call_id = message.get("tool_call_id") if isinstance(message.get("tool_call_id"), str) else None
            if call_id in pending:
                pending.remove(call_id)
            elif pending:
                call_id = pending.pop(0)
            else:
                call_id = None
            if call_id is None:   # a result with no call to attach it to would be rejected by the API: keep it as plain context
                out.append({"role": "user", "content": "Tool result: " + _text(content)})
            else:
                out.append({"role": "tool", "tool_call_id": call_id, "content": _text(content)})

        elif role in ("system", "user"):
            out.append({"role": role, "content": _text(content)})
        else:
            out.append({"role": "user", "content": _text(content)})
    for message in out:                                    # last line of defence: never send array/None/dict content
        if not isinstance(message.get("content"), str):
            message["content"] = _text(message.get("content"))
    return out


def build_payload(messages, *, tools=None, json_mode=False, temperature=0.2, max_tokens=None, tool_choice=None) -> dict[str, Any]:
    safe_messages = sanitize_external_messages(messages)
    payload: dict[str, Any] = {"model": model(), "messages": convert_messages(safe_messages), "temperature": temperature, "stream": False}
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)
    if tools:
        payload["tools"] = tools
        if tool_choice is not None:
            payload["tool_choice"] = tool_choice
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    return payload


# ------------------------------------------------------------------ response conversion
def normalize_response(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise CloudflareError("Cloudflare Workers AI returned an unexpected response.")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict) or not isinstance(choices[0].get("message"), dict):
        errors = data.get("errors")
        code = errors[0].get("code") if isinstance(errors, list) and errors and isinstance(errors[0], dict) else None
        raise CloudflareError(_error_text(code=code) if code is not None else "Cloudflare Workers AI response is missing the message object.")
    choice = choices[0]
    raw = choice["message"]

    tool_calls = []
    raw_calls = raw.get("tool_calls")
    for call in raw_calls if isinstance(raw_calls, list) else []:
        function = call.get("function") if isinstance(call, dict) and isinstance(call.get("function"), dict) else None
        if function is None:
            continue
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments) if arguments.strip() else {}
            except ValueError:
                logger.warning("Cloudflare returned tool-call arguments that are not valid JSON; using an empty argument object")
                arguments = {}
        if not isinstance(arguments, dict):
            arguments = {}
        entry: dict[str, Any] = {"function": {"name": function.get("name"), "arguments": arguments}}
        if isinstance(call.get("id"), str) and call["id"]:
            entry["id"] = call["id"]
        tool_calls.append(entry)

    message: dict[str, Any] = {"role": "assistant", "content": _text(raw.get("content"))}
    if tool_calls:
        message["tool_calls"] = tool_calls
    result: dict[str, Any] = {"message": message}
    finish = choice.get("finish_reason")
    if finish is not None:
        result["done_reason"] = result["finish_reason"] = finish
    usage = data.get("usage")
    if isinstance(usage, dict):
        if isinstance(usage.get("prompt_tokens"), int):
            result["prompt_eval_count"] = usage["prompt_tokens"]
        if isinstance(usage.get("completion_tokens"), int):
            result["eval_count"] = usage["completion_tokens"]
    return result


# ------------------------------------------------------------------ errors and transport
def _error_text(*, status: int | None = None, code: Any = None) -> str:
    if code == 3036 or code == "3036":
        return "The Cloudflare Workers AI daily free allocation is used up. It resets at 00:00 UTC."
    if status == 429 or code == 3021 or code == "3021":
        return "Cloudflare Workers AI rate limit reached. Please try again in a minute."
    if status in (401, 403):
        return "Cloudflare rejected the credentials. Check CLOUDFLARE_API_TOKEN (Workers AI permission) and CLOUDFLARE_ACCOUNT_ID."
    if status == 404:
        return "Cloudflare could not find the account or model. Check CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_AI_MODEL."
    if status:
        return f"Cloudflare Workers AI returned HTTP {status}."
    return f"Cloudflare Workers AI returned error code {code}."


_AUTH_HEADER = re.compile(r"(?i)\bauthorization\b\s*[:=]\s*(?:(?:bearer|basic)\s+)?\S+")
_AUTH_SCHEME = re.compile(r"(?i)\b(?:bearer|basic)\s+\S+")
_LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-]{32,}")      # API tokens, account ids and similar opaque strings
_SAFE_CODE = re.compile(r"^[\w.\-]{1,32}$")


def _sanitize_detail(text: str, limit: int = 300) -> str:
    """Cloudflare's own error text, made safe to show: credentials, auth headers and long opaque strings are masked,
    whitespace is collapsed and the length is capped. (We never add the request body to an error, so it cannot appear.)"""
    for secret in (_env("CLOUDFLARE_API_TOKEN"), _env("CLOUDFLARE_ACCOUNT_ID")):
        if secret:
            text = text.replace(secret, "[redacted]")
    text = _LONG_TOKEN.sub("[redacted]", _AUTH_SCHEME.sub("[redacted]", _AUTH_HEADER.sub("[redacted]", text)))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def _error_details(response: httpx.Response) -> tuple[Any, str]:
    """(code, message) from Cloudflare's JSON error body: {"errors": [{"code", "message"}]} or {"error": {...}/"text"}.
    Anything missing, malformed or of an unexpected type is ignored, never raised."""
    try:
        body = response.json()
    except ValueError:
        return None, ""
    entry = None
    if isinstance(body, dict):
        errors = body.get("errors")
        if isinstance(errors, list) and errors:
            entry = errors[0]
        elif body.get("error") is not None:
            entry = body["error"]
    code, message = None, ""
    if isinstance(entry, dict):
        code, message = entry.get("code"), entry.get("message")
    elif isinstance(entry, str):
        message = entry
    if isinstance(code, bool) or not isinstance(code, (int, str)) or not _SAFE_CODE.match(str(code)):
        code = None
    return code, _sanitize_detail(message) if isinstance(message, str) else ""


def _status_error(response: httpx.Response) -> CloudflareError:
    code, detail = _error_details(response)
    text = _error_text(status=response.status_code, code=code)
    if code is not None and f"error code {code}" not in text:
        text += f" (Cloudflare error code {code})"
    if detail:
        text += f" Cloudflare says: {detail}"
    return CloudflareError(text)


async def cloudflare_chat(messages, *, tools=None, json_mode=False, temperature=0.2, max_tokens=None, tool_choice=None) -> dict[str, Any]:
    if not credentials_configured():
        raise CloudflareError(f"Cloudflare Workers AI credentials are not configured. {CREDENTIAL_HELP}")
    if not account_id_valid():
        raise CloudflareError(ACCOUNT_ID_HELP)           # the value is never echoed
    url = f"{API_BASE}/{_env('CLOUDFLARE_ACCOUNT_ID')}/ai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {_env('CLOUDFLARE_API_TOKEN')}", "Content-Type": "application/json"}
    payload = build_payload(messages, tools=tools, json_mode=json_mode, temperature=temperature,
                            max_tokens=max_tokens, tool_choice=tool_choice)
    seconds = timeout_seconds()
    data = None
    for attempt in (1, 2):
        try:
            async with httpx.AsyncClient(timeout=seconds) as client:
                response = await client.post(url, json=payload, headers=headers)
            if response.status_code in (502, 503, 504) and attempt == 1:
                await asyncio.sleep(2)
                continue
            if response.status_code >= 400:
                raise _status_error(response)
            data = response.json()
            break
        except CloudflareError:
            raise
        except httpx.TimeoutException:
            raise OllamaTimeout(f"Cloudflare Workers AI request timed out after {seconds:g} seconds.") from None
        except httpx.RequestError:
            if attempt == 1:
                await asyncio.sleep(2)
                continue
            raise CloudflareError("Cannot connect to Cloudflare Workers AI. Check the network connection.") from None
        except ValueError:
            raise CloudflareError("Cloudflare Workers AI returned an invalid JSON response.") from None
    try:
        return normalize_response(data)
    except CloudflareError as exc:
        raise CloudflareError(_redact(str(exc))) from None


def status() -> dict[str, Any]:
    """Configuration status only: no network call (a probe would spend free-tier quota). Availability is confirmed by the first request."""
    base = {"provider": "cloudflare", "model": model()}
    if not credentials_configured():
        return {**base, "connected": False, "model_available": False, "status": "misconfigured",
                "message": f"Cloudflare Workers AI credentials are not configured. {CREDENTIAL_HELP}"}
    if not account_id_valid():
        return {**base, "connected": False, "model_available": False, "status": "misconfigured", "message": ACCOUNT_ID_HELP}
    return {**base, "connected": True, "model_available": True, "status": "configured",
            "message": "Credentials are set. Availability is confirmed on the first AI request."}
