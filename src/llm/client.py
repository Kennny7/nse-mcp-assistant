"""Provider-agnostic OpenAI-compatible LLM client with strict JSON validation."""

from __future__ import annotations

import asyncio
import json
import random
import time
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

from src.config import EndpointSpec
from src.observability.logging import get_logger, redact_text
from src.observability.metrics import LLM_CALL_COUNT, LLM_CALL_LATENCY_S, LLM_TOKENS_TOTAL

logger = get_logger(__name__)


class LLMError(Exception):
    """Base error for LLM client failures."""

    def __init__(self, message: str, *, endpoint_id: str = "", status_code: int | None = None):
        super().__init__(redact_text(message))
        self.endpoint_id = endpoint_id
        self.status_code = status_code


class LLMTransientError(LLMError):
    """Retryable transient error (timeout, 429, 502/503/504, network error)."""


class LLMClientError(LLMError):
    """Non-retryable client error (400/401/403/404)."""


class LLMValidationError(LLMError):
    """Malformed or schema-violating model output (rejected without guessing)."""


class AllProvidersUnavailableError(LLMError):
    """Raised when every endpoint in the fallback chain failed or is in cooldown."""


class LLMResponse(BaseModel):
    """Normalised response returned by any LLM provider implementation."""

    content: str
    parsed_json: dict[str, Any] | None = None
    provider: str
    model: str
    endpoint_id: str
    trust_tier: str
    latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    finish_reason: str | None = None
    retries: int = 0
    fallback_used: bool = False
    fallback_from: list[str] = Field(default_factory=list)


class LLMClient(Protocol):
    """Uniform interface implemented by all model providers."""

    spec: EndpointSpec

    async def generate(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        json_schema: dict[str, Any] | None = None,
        require_json: bool = False,
        temperature: float = 0.0,
        seed: int | None = 42,
        max_tokens: int = 1200,
        timeout_s: float = 45.0,
        max_retries: int = 3,
    ) -> LLMResponse: ...

    async def probe(self, timeout_s: float = 5.0) -> tuple[bool, float | None, str | None]: ...


def _validate_simple_json_schema(data: dict[str, Any], schema: dict[str, Any]) -> None:
    """Validate required fields and top-level primitive/container types strictly."""
    required = schema.get("required", [])
    for field_name in required:
        if field_name not in data:
            raise LLMValidationError(f"Missing required JSON field: {field_name}")

    properties = schema.get("properties", {})
    type_map: dict[str, type[Any] | tuple[type[Any], ...]] = {
        "string": str,
        "number": (int, float),
        "integer": int,
        "boolean": bool,
        "array": list,
        "object": dict,
    }
    for key, spec in properties.items():
        if key not in data or data[key] is None:
            continue
        expected = spec.get("type")
        if expected in type_map:
            if expected in {"number", "integer"} and isinstance(data[key], bool):
                raise LLMValidationError(f"Field '{key}' expected {expected}, got bool")
            if not isinstance(data[key], type_map[expected]):
                raise LLMValidationError(
                    f"Field '{key}' expected {expected}, got {type(data[key]).__name__}"
                )


def parse_strict_json(content: str, schema: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse JSON strictly; reject malformed output instead of repairing by guessing."""
    stripped = content.strip()
    if stripped.startswith("```"):
        # Only strip exact enclosing markdown fence if payload inside is valid JSON.
        lines = stripped.splitlines()
        if len(lines) >= 3 and lines[-1].strip() == "```":
            stripped = "\n".join(lines[1:-1]).strip()
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise LLMValidationError(f"Model returned invalid JSON: {exc.msg}") from exc
    if not isinstance(parsed, dict):
        raise LLMValidationError("Model JSON output must be a JSON object.")
    if schema is not None:
        _validate_simple_json_schema(parsed, schema)
    return parsed


class OpenAICompatibleLLMClient:
    """Async client for OpenAI-compatible chat endpoints (HF Router, Groq, Together, vLLM)."""

    def __init__(
        self,
        spec: EndpointSpec,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.spec = spec
        self._http = http_client

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        secret = self.spec.api_key.get_secret_value().strip()
        if secret and secret != "not-needed":  # noqa: S105
            headers["Authorization"] = f"Bearer {secret}"
        return headers

    def _chat_url(self) -> str:
        base = self.spec.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _models_url(self) -> str:
        base = self.spec.base_url.rstrip("/")
        if base.endswith("/v1"):
            return f"{base}/models"
        return f"{base}/models"

    async def generate(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        json_schema: dict[str, Any] | None = None,
        require_json: bool = False,
        temperature: float = 0.0,
        seed: int | None = 42,
        max_tokens: int = 1200,
        timeout_s: float = 45.0,
        max_retries: int = 3,
    ) -> LLMResponse:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": self.spec.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if seed is not None:
            payload["seed"] = seed
        if json_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "assistant_output", "schema": json_schema, "strict": False},
            }
        elif require_json:
            payload["response_format"] = {"type": "json_object"}

        retries = 0
        last_exc: Exception | None = None
        owns_client = self._http is None
        client = self._http or httpx.AsyncClient(timeout=timeout_s)
        try:
            for attempt in range(max_retries + 1):
                start = time.perf_counter()
                try:
                    resp = await client.post(
                        self._chat_url(),
                        headers=self._headers(),
                        json=payload,
                        timeout=timeout_s,
                    )
                    elapsed_ms = (time.perf_counter() - start) * 1000.0
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = LLMTransientError(
                        f"{type(exc).__name__}: {exc}",
                        endpoint_id=self.spec.endpoint_id,
                    )
                    if attempt < max_retries:
                        retries += 1
                        backoff = min(4.0, (0.35 * (2**attempt))) + random.uniform(0.05, 0.25)  # noqa: S311
                        await asyncio.sleep(backoff)
                        continue
                    LLM_CALL_COUNT.labels(
                        self.spec.provider, self.spec.model, "transient_err"
                    ).inc()
                    raise last_exc from exc

                status = resp.status_code
                if status in {400, 401, 403, 404}:
                    # Never retry client errors; surface response_format incompatibility cleanly.
                    body_snippet = redact_text(resp.text[:300])
                    if status == 400 and "response_format" in payload:
                        payload.pop("response_format", None)
                        retries += 1
                        logger.info(
                            "llm_dropped_response_format",
                            endpoint_id=self.spec.endpoint_id,
                            model=self.spec.model,
                        )
                        continue
                    LLM_CALL_COUNT.labels(
                        self.spec.provider, self.spec.model, f"http_{status}"
                    ).inc()
                    raise LLMClientError(
                        f"HTTP {status} from {self.spec.model}: {body_snippet}",
                        endpoint_id=self.spec.endpoint_id,
                        status_code=status,
                    )

                if status in {429, 502, 503, 504} or status >= 500:
                    body_snippet = redact_text(resp.text[:300])
                    last_exc = LLMTransientError(
                        f"HTTP {status} from {self.spec.model}: {body_snippet}",
                        endpoint_id=self.spec.endpoint_id,
                        status_code=status,
                    )
                    if attempt < max_retries:
                        retries += 1
                        backoff = min(5.0, (0.5 * (2**attempt))) + random.uniform(0.05, 0.35)  # noqa: S311
                        await asyncio.sleep(backoff)
                        continue
                    LLM_CALL_COUNT.labels(
                        self.spec.provider, self.spec.model, f"http_{status}"
                    ).inc()
                    raise last_exc

                if status >= 300:
                    LLM_CALL_COUNT.labels(
                        self.spec.provider, self.spec.model, f"http_{status}"
                    ).inc()
                    raise LLMClientError(
                        f"Unexpected HTTP {status}: {redact_text(resp.text[:300])}",
                        endpoint_id=self.spec.endpoint_id,
                        status_code=status,
                    )

                try:
                    data = resp.json()
                    choices = data.get("choices") or []
                    if not choices:
                        raise LLMValidationError(
                            "Empty choices array in LLM response",
                            endpoint_id=self.spec.endpoint_id,
                        )
                    message = choices[0].get("message") or {}
                    content = message.get("content")
                    if not isinstance(content, str) or not content.strip():
                        reasoning = message.get("reasoning_content")
                        hint = (
                            " (reasoning_content consumed token budget before final answer)"
                            if isinstance(reasoning, str) and reasoning.strip()
                            else ""
                        )
                        raise LLMValidationError(
                            f"Empty content in LLM response{hint}",
                            endpoint_id=self.spec.endpoint_id,
                        )
                except LLMValidationError:
                    LLM_CALL_COUNT.labels(self.spec.provider, self.spec.model, "malformed").inc()
                    raise
                except Exception as exc:
                    LLM_CALL_COUNT.labels(self.spec.provider, self.spec.model, "malformed").inc()
                    raise LLMValidationError(
                        f"Malformed JSON payload from provider: {exc}",
                        endpoint_id=self.spec.endpoint_id,
                    ) from exc

                parsed_json: dict[str, Any] | None = None
                if require_json or json_schema is not None:
                    parsed_json = parse_strict_json(content, json_schema)

                usage = data.get("usage") or {}
                prompt_tokens = int(usage.get("prompt_tokens") or 0)
                completion_tokens = int(usage.get("completion_tokens") or 0)
                total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))

                LLM_CALL_COUNT.labels(self.spec.provider, self.spec.model, "ok").inc()
                LLM_CALL_LATENCY_S.labels(self.spec.provider, self.spec.model).observe(
                    elapsed_ms / 1000.0
                )
                if prompt_tokens:
                    LLM_TOKENS_TOTAL.labels(self.spec.provider, self.spec.model, "prompt").inc(
                        prompt_tokens
                    )
                if completion_tokens:
                    LLM_TOKENS_TOTAL.labels(self.spec.provider, self.spec.model, "completion").inc(
                        completion_tokens
                    )

                return LLMResponse(
                    content=content.strip(),
                    parsed_json=parsed_json,
                    provider=self.spec.provider,
                    model=self.spec.model,
                    endpoint_id=self.spec.endpoint_id,
                    trust_tier=self.spec.trust_tier,
                    latency_ms=round(elapsed_ms, 2),
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    finish_reason=choices[0].get("finish_reason"),
                    retries=retries,
                )

            raise LLMTransientError(
                f"Exhausted retries for {self.spec.model}: {last_exc}",
                endpoint_id=self.spec.endpoint_id,
            )
        finally:
            if owns_client:
                await client.aclose()

    async def probe(self, timeout_s: float = 5.0) -> tuple[bool, float | None, str | None]:
        """Lightweight /v1/models health probe (falls back to status check without leaking keys)."""
        owns_client = self._http is None
        client = self._http or httpx.AsyncClient(timeout=timeout_s)
        start = time.perf_counter()
        try:
            resp = await client.get(
                self._models_url(),
                headers=self._headers(),
                timeout=timeout_s,
            )
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            if 200 <= resp.status_code < 300:
                return True, elapsed_ms, None
            # Auth-gated endpoints may return 401 without a valid key or Inference scope.
            return False, elapsed_ms, f"HTTP {resp.status_code}"
        except Exception as exc:
            return False, None, redact_text(f"{type(exc).__name__}: {exc}")
        finally:
            if owns_client:
                await client.aclose()
