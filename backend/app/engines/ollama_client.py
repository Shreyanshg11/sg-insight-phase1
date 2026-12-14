
"""Shared local Ollama client for SG-Insight."""

import asyncio
import json
import os
from typing import Any

import httpx


OLLAMA_BASE_URL = os.getenv(
    "OLLAMA_BASE_URL",
    "http://localhost:11434",
).rstrip("/")

OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")

OLLAMA_TIMEOUT = float(os.getenv("OLLAMA_TIMEOUT", "180"))

# Optional bearer token for a remote/private Ollama host (for example a private Hugging Face Space). Never logged.
OLLAMA_API_KEY = os.getenv("OLLAMA_API_KEY", "").strip()

# Keep the model loaded between questions so a CPU host does not reload it (slow) on every request.
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m").strip() or "30m"

# A small CPU host can only run a few generations at once. Extra requests wait in line up to this long,
# then get a clear "busy" error instead of piling up into timeouts.
try:
    OLLAMA_MAX_CONCURRENCY = max(1, int(os.getenv("OLLAMA_MAX_CONCURRENCY", "1")))
except ValueError:
    OLLAMA_MAX_CONCURRENCY = 1
try:
    OLLAMA_QUEUE_WAIT = max(1.0, float(os.getenv("OLLAMA_QUEUE_WAIT", "120")))
except ValueError:
    OLLAMA_QUEUE_WAIT = 120.0

_gate: "asyncio.Semaphore | None" = None


def auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {OLLAMA_API_KEY}"} if OLLAMA_API_KEY else {}


def _get_gate() -> "asyncio.Semaphore":
    global _gate
    if _gate is None:
        _gate = asyncio.Semaphore(OLLAMA_MAX_CONCURRENCY)
    return _gate


class OllamaError(RuntimeError):
    """Raised when the local Ollama service fails."""


class OllamaBusy(OllamaError):
    """Too many questions are already waiting for the shared Ollama host."""


class OllamaTimeout(OllamaError):
    """The request exceeded OLLAMA_TIMEOUT (subclass, so existing `except OllamaError` still catches it)."""


async def ollama_chat(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    json_mode: bool = False,
    temperature: float = 0.2,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """Send a chat request to the locally running Ollama service."""

    payload: dict[str, Any] = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "keep_alive": OLLAMA_KEEP_ALIVE,
        "options": {
            "temperature": temperature,
        },
    }

    if max_tokens is not None:
        # Caps generation (Ollama's num_predict). Without it a small CPU-bound model can keep generating
        # until the context is full, which is what turns a hard question into a 180 s timeout.
        payload["options"]["num_predict"] = int(max_tokens)

    if tools:
        payload["tools"] = tools

    if json_mode:
        payload["format"] = "json"

    try:
        await asyncio.wait_for(_get_gate().acquire(), timeout=OLLAMA_QUEUE_WAIT)
    except asyncio.TimeoutError as exc:
        raise OllamaBusy(
            "The AI assistant is busy answering other questions. Please try again in a minute."
        ) from exc

    try:
        result = None
        for attempt in (1, 2):
            try:
                async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT) as client:
                    response = await client.post(
                        f"{OLLAMA_BASE_URL}/api/chat",
                        json=payload,
                        headers=auth_headers(),
                    )
                    response.raise_for_status()
                    result = response.json()
                break

            except httpx.TimeoutException as exc:
                raise OllamaTimeout(
                    f"Ollama request timed out after {OLLAMA_TIMEOUT} seconds."
                ) from exc

            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                if code in (502, 503, 504) and attempt == 1:
                    await asyncio.sleep(5)  # host is waking up or loading the model: retry once
                    continue
                if code in (401, 403):
                    raise OllamaError(
                        "The Ollama host rejected the access token. Check OLLAMA_API_KEY."
                    ) from exc
                raise OllamaError(
                    f"Ollama returned HTTP {code}. Check the Ollama service logs for details."
                ) from exc

            except httpx.RequestError as exc:
                if attempt == 1:
                    await asyncio.sleep(5)
                    continue
                raise OllamaError(
                    "Cannot connect to the configured Ollama service. Check OLLAMA_BASE_URL and make sure the service is running."
                ) from exc

            except (ValueError, json.JSONDecodeError) as exc:
                raise OllamaError("Ollama returned an invalid JSON response.") from exc
    finally:
        _get_gate().release()

    if not isinstance(result.get("message"), dict):
        raise OllamaError("Ollama response is missing the message object.")

    return result
