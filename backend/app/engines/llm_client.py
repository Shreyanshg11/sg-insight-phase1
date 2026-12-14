"""LLM client facade shared by SG-Insight's AI features: Ollama (default) or Cloudflare Workers AI (AI_PROVIDER=cloudflare)."""
import os
import threading
import time

from app.engines import cloudflare_client, ollama_client
from app.engines.ollama_client import OllamaError

SUPPORTED_PROVIDERS = ("ollama", "cloudflare")


class AIConfigError(OllamaError):
    """Raised when a removed or unsupported provider is configured."""


class AIBudgetExceeded(OllamaError):
    """The configured global AI request budget is used up for the current period."""


def _env_number(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "") or default)
    except ValueError:
        return default
    return value if value >= 0 else default


class _RequestBudget:
    """Process-wide fixed-window counter of model requests (SG_INSIGHT_AI_BUDGET_REQUESTS per
    SG_INSIGHT_AI_BUDGET_WINDOW_HOURS, default 24 h; 0/unset = unlimited). The check and the increment happen under one lock, so
    concurrent requests can never overspend. It is IN MEMORY: it resets on every restart or redeploy and is per process, so it
    is a safety valve against runaway usage, NOT a durable or exact billing control (the provider's own dashboard/limits are)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._window_start: float | None = None
        self._used = 0

    def acquire(self) -> None:
        limit = int(_env_number("SG_INSIGHT_AI_BUDGET_REQUESTS", 0))
        if limit <= 0:
            return
        window = max(60.0, _env_number("SG_INSIGHT_AI_BUDGET_WINDOW_HOURS", 24) * 3600)
        now = time.monotonic()
        with self._lock:
            if self._window_start is None or now - self._window_start >= window:
                self._window_start, self._used = now, 0
            if self._used >= limit:
                minutes = max(1, int((window - (now - self._window_start)) // 60) + 1)
                raise AIBudgetExceeded(
                    f"The AI assistant's request budget for this period is used up. It resets in about {minutes} minutes.")
            self._used += 1

    def reset(self) -> None:
        with self._lock:
            self._window_start, self._used = None, 0


budget = _RequestBudget()


def resolve_provider() -> str:
    configured = (os.getenv("AI_PROVIDER") or "ollama").strip().lower()
    if configured not in SUPPORTED_PROVIDERS:
        raise AIConfigError("AI_PROVIDER only supports 'ollama' (default) or 'cloudflare'. Remove other provider settings.")
    return configured


def _current() -> str:
    """Provider for labels and model names: never raises, an invalid setting reads as Ollama (chat() reports the error)."""
    try:
        return resolve_provider()
    except AIConfigError:
        return "ollama"


async def chat(messages, *, tools=None, json_mode: bool = False, temperature=0.2, max_tokens=None, tool_choice=None) -> dict:
    provider = resolve_provider()
    budget.acquire()                                    # one unit per model request, whichever provider answers
    if provider == "cloudflare":
        return await cloudflare_client.cloudflare_chat(
            messages, tools=tools, json_mode=json_mode, temperature=temperature, max_tokens=max_tokens, tool_choice=tool_choice)
    kwargs = {"tools": tools, "json_mode": json_mode, "temperature": temperature}   # tool_choice has no Ollama equivalent
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    return await ollama_client.ollama_chat(messages, **kwargs)


def active_model() -> str:
    return cloudflare_client.model() if _current() == "cloudflare" else ollama_client.OLLAMA_MODEL


def timeout_seconds() -> float:
    return cloudflare_client.timeout_seconds() if _current() == "cloudflare" else ollama_client.OLLAMA_TIMEOUT


def label() -> str:
    return "Cloudflare Workers AI" if _current() == "cloudflare" else "local Ollama"


def local_prefix() -> str:
    return "Cloudflare " if _current() == "cloudflare" else "Local "


async def provider_status(ollama_status) -> dict:
    try:
        provider = resolve_provider()
    except AIConfigError as exc:
        return {"provider": "ollama", "connected": False, "model": active_model(), "model_available": False,
                "status": "misconfigured", "message": str(exc)}
    if provider == "cloudflare":
        return cloudflare_client.status()
    return await ollama_status()
