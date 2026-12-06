"""LLM client protocol, OpenAI-compatible HTTP adapter, and deterministic mock client."""

from __future__ import annotations

import json
import os
import re
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from src.config import LLMSettings

TModel = TypeVar("TModel", bound=BaseModel)

_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_RATE_LIMIT_WINDOW_SECONDS = 60.0

_PROVIDER_DEFAULTS: dict[str, tuple[str, str]] = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
    "openai": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
    "gemini": (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "GEMINI_API_KEY",
    ),
}


class LLMClientError(RuntimeError):
    """Raised when an LLM request fails or returns invalid structured JSON."""


class LLMClient(Protocol):
    """Thin protocol for structured JSON completion across LLM providers or mocks."""

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
    ) -> TModel:
        """Invoke the model and validate its JSON response against ``response_model``."""
        ...


@dataclass(frozen=True)
class LLMCallRecord:
    """Recorded invocation captured by MockLLMClient for test assertions."""

    system_prompt: str
    user_prompt: str
    response_model: type[BaseModel]


def _extract_json_payload(raw_text: str) -> Any:
    stripped = raw_text.strip()
    fence_match = _FENCE_RE.match(stripped)
    if fence_match:
        stripped = fence_match.group(1).strip()

    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start != -1 and end > start:
            return json.loads(stripped[start : end + 1])
        raise


def _parse_retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        delay = float(raw.strip())
        return max(0.0, delay)
    except ValueError:
        return None


def _estimate_request_tokens(system_prompt: str, user_prompt: str) -> int:
    return max(1, (len(system_prompt) + len(user_prompt)) // 4 + 500)


class OpenAICompatibleLLMClient:
    """HTTP JSON-mode client for Groq, OpenAI, or Gemini OpenAI-compatible endpoints."""

    def __init__(
        self,
        *,
        model: str,
        api_key: str,
        endpoint_url: str,
        temperature: float = 0.1,
        rpm_limit: int = 30,
        tpm_limit: int = 8000,
        timeout: float = 60.0,
        max_retries: int = 4,
        base_delay: float = 1.5,
        client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if not api_key:
            raise LLMClientError("Missing API key for OpenAICompatibleLLMClient.")
        self.model = model
        self.api_key = api_key
        self.endpoint_url = endpoint_url
        self.temperature = temperature
        self.rpm_limit = max(1, rpm_limit)
        self.tpm_limit = max(500, tpm_limit)
        self.timeout = timeout
        self.max_retries = max_retries
        self.base_delay = base_delay
        self._client = client
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn
        self._history: deque[tuple[float, int]] = deque()

    def _prune_history(self, now: float) -> None:
        cutoff = now - _RATE_LIMIT_WINDOW_SECONDS
        while self._history and self._history[0][0] <= cutoff:
            self._history.popleft()

    def _pace_request(self, estimated_tokens: int) -> None:
        while self._history:
            now = self._clock_fn()
            self._prune_history(now)
            if not self._history:
                break
            used_tokens = sum(toks for _, toks in self._history)
            over_rpm = len(self._history) >= self.rpm_limit
            over_tpm = used_tokens + estimated_tokens > self.tpm_limit
            if not over_rpm and not over_tpm:
                break
            wait_seconds = max(0.1, (self._history[0][0] + _RATE_LIMIT_WINDOW_SECONDS) - now + 0.1)
            self._sleep_fn(wait_seconds)
            self._prune_history(self._clock_fn())

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
    ) -> TModel:
        schema_json = json.dumps(response_model.model_json_schema(), ensure_ascii=False)
        augmented_system = (
            f"{system_prompt}\n\n"
            "Respond ONLY with a valid JSON object matching this JSON Schema:\n"
            f"{schema_json}"
        )
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": augmented_system},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        estimated_tokens = _estimate_request_tokens(augmented_system, user_prompt)

        owns_client = self._client is None
        http_client = self._client or httpx.Client(timeout=self.timeout)
        try:
            last_error: Exception | None = None
            for attempt in range(self.max_retries + 1):
                self._pace_request(estimated_tokens)
                retry_after: float | None = None
                try:
                    response = http_client.post(
                        self.endpoint_url,
                        headers=headers,
                        json=payload,
                    )
                    if response.status_code in _RETRYABLE_STATUS_CODES:
                        retry_after = _parse_retry_after(response)
                        last_error = httpx.HTTPStatusError(
                            f"HTTP {response.status_code} from LLM endpoint",
                            request=response.request,
                            response=response,
                        )
                    else:
                        response.raise_for_status()
                        body = response.json()
                        usage = body.get("usage") if isinstance(body, dict) else None
                        total_tokens = (
                            int(usage["total_tokens"])
                            if isinstance(usage, dict) and isinstance(usage.get("total_tokens"), int)
                            else estimated_tokens
                        )
                        self._history.append((self._clock_fn(), total_tokens))
                        content = body["choices"][0]["message"]["content"]
                        parsed = _extract_json_payload(content)
                        return response_model.model_validate(parsed)
                except (
                    httpx.HTTPError,
                    KeyError,
                    IndexError,
                    TypeError,
                    ValueError,
                    ValidationError,
                ) as exc:
                    last_error = exc

                if attempt < self.max_retries:
                    delay = (
                        retry_after
                        if retry_after is not None
                        else min(60.0, self.base_delay * (2**attempt))
                    )
                    self._sleep_fn(delay)

            raise LLMClientError(
                f"LLM completion failed for {response_model.__name__}: {last_error}"
            ) from last_error
        finally:
            if owns_client:
                http_client.close()


class MockLLMClient:
    """Deterministic offline LLM client driven by queued payloads or a handler callable."""

    def __init__(
        self,
        *,
        responses: Sequence[BaseModel | dict[str, Any]] | None = None,
        handler: Callable[[str, str, type[BaseModel]], BaseModel | dict[str, Any]] | None = None,
    ) -> None:
        self._queue = list(responses or [])
        self._handler = handler
        self.calls: list[LLMCallRecord] = []

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
    ) -> TModel:
        self.calls.append(
            LLMCallRecord(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_model=response_model,
            )
        )
        if self._handler is not None:
            raw = self._handler(system_prompt, user_prompt, response_model)
        elif self._queue:
            raw = self._queue.pop(0)
        else:
            raise LLMClientError(
                f"MockLLMClient exhausted all queued responses on {response_model.__name__}."
            )

        if isinstance(raw, response_model):
            return raw
        if isinstance(raw, BaseModel):
            return response_model.model_validate(raw.model_dump())
        return response_model.model_validate(raw)


def build_llm_client(
    settings: LLMSettings,
    *,
    environ: Mapping[str, str] | None = None,
    endpoint_url: str | None = None,
    client: httpx.Client | None = None,
) -> OpenAICompatibleLLMClient:
    """Construct an OpenAICompatibleLLMClient from LLMSettings and environment variables."""
    provider = settings.provider.strip().lower()
    if provider not in _PROVIDER_DEFAULTS and not endpoint_url:
        supported = ", ".join(sorted(_PROVIDER_DEFAULTS))
        raise LLMClientError(
            f"Unsupported LLM provider '{settings.provider}'. Supported: {supported}."
        )

    default_url, default_env_var = _PROVIDER_DEFAULTS.get(provider, ("", "LLM_API_KEY"))
    env_map = environ if environ is not None else os.environ
    api_key = env_map.get(default_env_var, "").strip()
    if not api_key:
        raise LLMClientError(
            f"Missing environment variable '{default_env_var}' for LLM provider '{provider}'."
        )

    return OpenAICompatibleLLMClient(
        model=settings.model,
        api_key=api_key,
        endpoint_url=endpoint_url or default_url,
        temperature=settings.temperature,
        rpm_limit=settings.rpm_limit,
        tpm_limit=settings.tpm_limit,
        client=client,
    )
