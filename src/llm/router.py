"""Fallback LLM router enforcing single-attempt chain, cooldowns, budgets, and probes."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from src.config import EndpointSpec, Settings
from src.llm.client import (
    AllProvidersUnavailableError,
    LLMClient,
    LLMClientError,
    LLMError,
    LLMResponse,
    OpenAICompatibleLLMClient,
)
from src.llm.cooldown import CooldownStore
from src.observability.logging import get_logger
from src.observability.metrics import LLM_ENDPOINT_HEALTHY, LLM_FALLBACK_TOTAL
from src.schemas import EndpointHealth

logger = get_logger(__name__)


class FallbackLLMRouter:
    """Executes primary -> secondary -> private endpoints with Redis cooldown circuit breaking."""

    def __init__(
        self,
        endpoints: list[EndpointSpec],
        cooldowns: CooldownStore,
        settings: Settings,
        client_factory: Callable[[EndpointSpec], LLMClient] | None = None,
    ) -> None:
        self.endpoints = endpoints
        self.cooldowns = cooldowns
        self.settings = settings
        factory = client_factory or (lambda spec: OpenAICompatibleLLMClient(spec))
        self.clients: dict[str, LLMClient] = {spec.endpoint_id: factory(spec) for spec in endpoints}

    def _select_chain(self, model_override: str | None = None) -> list[EndpointSpec]:
        if not model_override:
            return list(self.endpoints)
        # Allow benchmark harness to pin a single model (by exact model id or endpoint_id).
        matched = [
            spec
            for spec in self.endpoints
            if spec.model == model_override or spec.endpoint_id == model_override
        ]
        if matched:
            return matched
        raise AllProvidersUnavailableError(
            f"Requested model_override '{model_override}' is not configured in LLM chain."
        )

    async def generate(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        json_schema: dict[str, Any] | None = None,
        require_json: bool = False,
        model_override: str | None = None,
        temperature: float | None = None,
        seed: int | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        chain = self._select_chain(model_override)
        if not chain:
            raise AllProvidersUnavailableError("No LLM endpoints are configured.")

        temp = self.settings.llm_temperature if temperature is None else temperature
        req_seed = self.settings.llm_seed if seed is None else seed
        req_max_tokens = self.settings.llm_max_tokens if max_tokens is None else max_tokens
        deadline = time.monotonic() + self.settings.llm_total_budget_s

        skipped_or_failed: list[str] = []
        errors: list[str] = []
        prev_failed_id: str | None = None

        for idx, spec in enumerate(chain):
            remaining_budget = deadline - time.monotonic()
            if remaining_budget <= 0.5:
                errors.append(f"global_budget_exhausted_before:{spec.endpoint_id}")
                break

            if model_override is None and await self.cooldowns.is_in_cooldown(spec.endpoint_id):
                skipped_or_failed.append(spec.endpoint_id)
                errors.append(f"{spec.endpoint_id}:in_cooldown")
                prev_failed_id = spec.endpoint_id
                logger.info("llm_skip_cooldown", endpoint_id=spec.endpoint_id)
                continue

            if prev_failed_id is not None:
                LLM_FALLBACK_TOTAL.labels(
                    prev_failed_id, spec.endpoint_id, "error_or_cooldown"
                ).inc()

            per_call_timeout = min(self.settings.llm_request_timeout_s, max(1.0, remaining_budget))
            client = self.clients[spec.endpoint_id]
            try:
                response = await client.generate(
                    prompt,
                    system_prompt=system_prompt,
                    json_schema=json_schema,
                    require_json=require_json,
                    temperature=temp,
                    seed=req_seed,
                    max_tokens=req_max_tokens,
                    timeout_s=per_call_timeout,
                    max_retries=self.settings.llm_max_retries,
                )
                response.fallback_used = idx > 0 or bool(skipped_or_failed)
                response.fallback_from = skipped_or_failed
                await self.cooldowns.clear_cooldown(spec.endpoint_id)
                LLM_ENDPOINT_HEALTHY.labels(spec.endpoint_id, spec.model, spec.trust_tier).set(1)
                return response
            except LLMClientError as exc:
                # Non-retryable 4xx (except 400 response_format handled inside client)
                reason = f"client_error:{exc.status_code}"
                await self.cooldowns.set_cooldown(
                    spec.endpoint_id, self.settings.llm_cooldown_seconds, reason
                )
                LLM_ENDPOINT_HEALTHY.labels(spec.endpoint_id, spec.model, spec.trust_tier).set(0)
                skipped_or_failed.append(spec.endpoint_id)
                errors.append(f"{spec.endpoint_id}:{exc}")
                prev_failed_id = spec.endpoint_id
                logger.warning(
                    "llm_endpoint_failed",
                    endpoint_id=spec.endpoint_id,
                    trust_tier=spec.trust_tier,
                    error=str(exc),
                )
            except LLMError as exc:
                await self.cooldowns.set_cooldown(
                    spec.endpoint_id, self.settings.llm_cooldown_seconds, str(exc)
                )
                LLM_ENDPOINT_HEALTHY.labels(spec.endpoint_id, spec.model, spec.trust_tier).set(0)
                skipped_or_failed.append(spec.endpoint_id)
                errors.append(f"{spec.endpoint_id}:{exc}")
                prev_failed_id = spec.endpoint_id
                logger.warning(
                    "llm_endpoint_failed",
                    endpoint_id=spec.endpoint_id,
                    trust_tier=spec.trust_tier,
                    error=str(exc),
                )

        raise AllProvidersUnavailableError(
            "All LLM providers are unavailable or in cooldown. Details: " + "; ".join(errors)
        )

    async def probe_all(self) -> list[EndpointHealth]:
        """Probe all configured endpoints once and update Redis + Prometheus gauges."""
        now_iso = datetime.now(UTC).isoformat()
        results: list[EndpointHealth] = []
        for spec in self.endpoints:
            client = self.clients[spec.endpoint_id]
            ok, latency_ms, err = await client.probe(
                timeout_s=self.settings.llm_health_probe_timeout_s
            )
            if ok:
                await self.cooldowns.clear_cooldown(spec.endpoint_id)
                status: str = "healthy"
                LLM_ENDPOINT_HEALTHY.labels(spec.endpoint_id, spec.model, spec.trust_tier).set(1)
            else:
                await self.cooldowns.set_cooldown(
                    spec.endpoint_id,
                    self.settings.llm_cooldown_seconds,
                    err or "probe_failed",
                )
                status = "cooldown"
                LLM_ENDPOINT_HEALTHY.labels(spec.endpoint_id, spec.model, spec.trust_tier).set(0)
            payload: dict[str, Any] = {
                "status": status,
                "last_checked_at": now_iso,
                "last_error": err,
                "latency_ms": latency_ms,
            }
            await self.cooldowns.set_health(spec.endpoint_id, payload)
            rem = await self.cooldowns.remaining_seconds(spec.endpoint_id)
            results.append(
                EndpointHealth(
                    endpoint_id=spec.endpoint_id,
                    provider=spec.provider,
                    model=spec.model,
                    base_url=spec.base_url,
                    trust_tier=spec.trust_tier,
                    status="healthy" if ok else "cooldown",
                    cooldown_remaining_s=rem,
                    last_checked_at=now_iso,
                    last_error=err,
                    latency_ms=latency_ms,
                )
            )
        return results

    async def health_snapshot(self) -> list[EndpointHealth]:
        """Return current endpoint status table from Redis without issuing network calls."""
        snapshot: list[EndpointHealth] = []
        for spec in self.endpoints:
            rem = await self.cooldowns.remaining_seconds(spec.endpoint_id)
            cached = await self.cooldowns.get_health(spec.endpoint_id) or {}
            if rem > 0:
                status = "cooldown"
            elif cached.get("status") == "healthy":
                status = "healthy"
            elif cached.get("status") == "unhealthy":
                status = "unhealthy"
            else:
                status = "unknown"
            snapshot.append(
                EndpointHealth(
                    endpoint_id=spec.endpoint_id,
                    provider=spec.provider,
                    model=spec.model,
                    base_url=spec.base_url,
                    trust_tier=spec.trust_tier,
                    status=status,
                    cooldown_remaining_s=rem,
                    last_checked_at=cached.get("last_checked_at"),
                    last_error=cached.get("last_error"),
                    latency_ms=cached.get("latency_ms"),
                )
            )
        return snapshot

    async def run_probe_loop(self, stop_event: asyncio.Event) -> None:
        """Background task pinging every LLM endpoint every N seconds."""
        interval = max(10, self.settings.llm_health_probe_interval_s)
        while not stop_event.is_set():
            try:
                await self.probe_all()
            except Exception as exc:  # pragma: no cover
                logger.warning("llm_probe_loop_error", error=str(exc))
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            except TimeoutError:
                continue
