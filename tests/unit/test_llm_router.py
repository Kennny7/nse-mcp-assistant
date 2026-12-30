"""Unit tests for LLM client retries, strict JSON validation, cooldowns, and fallback routing."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from pydantic import SecretStr
from src.config import EndpointSpec, Settings
from src.llm.client import (
    AllProvidersUnavailableError,
    LLMClientError,
    LLMResponse,
    LLMTransientError,
    LLMValidationError,
    OpenAICompatibleLLMClient,
    parse_strict_json,
)
from src.llm.cooldown import InMemoryCooldownStore
from src.llm.router import FallbackLLMRouter
from src.observability.logging import redact_text, redact_value


def _spec(eid: str, model: str, tier: str = "public_api") -> EndpointSpec:
    return EndpointSpec(
        endpoint_id=eid,
        provider="hf_router" if tier == "public_api" else "openai_compat",
        base_url="https://example.test/v1",
        model=model,
        api_key=SecretStr("hf_secret1234567890"),
        trust_tier=tier,  # type: ignore[arg-type]
    )


def test_parse_strict_json_and_secret_redaction() -> None:
    parsed = parse_strict_json(
        '{"tool_name": "get_ltp_by_date", "arguments": {}}',
        {
            "type": "object",
            "required": ["tool_name", "arguments"],
            "properties": {"tool_name": {"type": "string"}, "arguments": {"type": "object"}},
        },
    )
    assert parsed["tool_name"] == "get_ltp_by_date"

    with pytest.raises(LLMValidationError):
        parse_strict_json("not valid json {")

    with pytest.raises(LLMValidationError):
        parse_strict_json('{"tool_name": "x"}', {"required": ["tool_name", "arguments"]})

    assert "hf_ABCDEFGHIJKLMNOP" not in redact_text("token=hf_ABCDEFGHIJKLMNOP")
    assert redact_value({"api_key": "secret"})["api_key"] == "[REDACTED]"


@pytest.mark.asyncio
async def test_client_does_not_retry_401_and_handles_reasoning_truncation() -> None:
    spec = _spec("p1", "test-model")
    mock_http = AsyncMock(spec=httpx.AsyncClient)
    mock_resp = MagicMock(status_code=401, text="unauthorized")
    mock_http.post.return_value = mock_resp

    client = OpenAICompatibleLLMClient(spec, http_client=mock_http)
    with pytest.raises(LLMClientError):
        await client.generate("hi", max_retries=3)
    assert mock_http.post.call_count == 1

    # Reasoning-only empty content must fail validation cleanly.
    mock_http.reset_mock()
    mock_http.post.return_value = MagicMock(
        status_code=200,
        json=lambda: {
            "choices": [
                {
                    "message": {"content": "", "reasoning_content": "thinking..."},
                    "finish_reason": "length",
                }
            ],
            "usage": {},
        },
    )
    with pytest.raises(LLMValidationError, match="reasoning_content"):
        await client.generate("hi", max_retries=0)


@pytest.mark.asyncio
async def test_client_retries_429_then_succeeds() -> None:
    spec = _spec("p1", "test-model")
    mock_http = AsyncMock(spec=httpx.AsyncClient)
    mock_http.post.side_effect = [
        MagicMock(status_code=429, text="rate limited"),
        MagicMock(
            status_code=200,
            json=lambda: {
                "choices": [{"message": {"content": "Verified answer."}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        ),
    ]
    client = OpenAICompatibleLLMClient(spec, http_client=mock_http)
    with patch("src.llm.client.asyncio.sleep", new=AsyncMock()):
        resp = await client.generate("hi", max_retries=2)
    assert resp.content == "Verified answer."
    assert resp.retries == 1
    assert resp.total_tokens == 15


@pytest.mark.asyncio
async def test_fallback_router_cooldowns_and_503_when_all_down() -> None:
    settings = Settings(llm_cooldown_seconds=60, llm_total_budget_s=10)
    cooldowns = InMemoryCooldownStore()
    ep1 = _spec("ep1", "model-a", "public_api")
    ep2 = _spec("ep2", "model-b", "untrusted_last_resort")

    class FakeClient:
        def __init__(self, spec: EndpointSpec, fail: bool) -> None:
            self.spec = spec
            self.fail = fail
            self.calls = 0

        async def generate(self, prompt: str, **kwargs: object) -> LLMResponse:
            self.calls += 1
            if self.fail:
                raise LLMTransientError("boom", endpoint_id=self.spec.endpoint_id)
            return LLMResponse(
                content="ok from fallback",
                provider=self.spec.provider,
                model=self.spec.model,
                endpoint_id=self.spec.endpoint_id,
                trust_tier=self.spec.trust_tier,
                latency_ms=12.0,
            )

        async def probe(self, timeout_s: float = 5.0) -> tuple[bool, float | None, str | None]:
            return (not self.fail, 5.0, "down" if self.fail else None)

    c1 = FakeClient(ep1, fail=True)
    c2 = FakeClient(ep2, fail=False)
    router = FallbackLLMRouter(
        [ep1, ep2],
        cooldowns,
        settings,
        client_factory=lambda s: c1 if s.endpoint_id == "ep1" else c2,  # type: ignore[arg-type,return-value]
    )

    resp = await router.generate("hello")
    assert resp.model == "model-b"
    assert resp.fallback_used is True
    assert await cooldowns.is_in_cooldown("ep1") is True

    # Second request must skip ep1 while in cooldown.
    resp2 = await router.generate("hello again")
    assert resp2.model == "model-b"
    assert c1.calls == 1

    # When all endpoints fail, raise AllProvidersUnavailableError (HTTP 503).
    c2.fail = True
    with pytest.raises(AllProvidersUnavailableError):
        await router.generate("third")
