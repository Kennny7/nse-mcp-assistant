"""Typed application settings loaded from environment variables and .env."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class EndpointSpec(BaseModel):
    """Configuration for a single OpenAI-compatible LLM endpoint."""

    endpoint_id: str
    provider: str
    base_url: str
    model: str
    api_key: SecretStr = Field(default_factory=lambda: SecretStr("not-needed"))
    trust_tier: Literal["public_api", "untrusted_last_resort"] = "public_api"

    def sanitized_dict(self) -> dict[str, str]:
        """Return non-secret metadata safe for logging and health endpoints."""
        return {
            "endpoint_id": self.endpoint_id,
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "trust_tier": self.trust_tier,
        }


def _expand_env_ref(value: str, hf_token: str) -> str:
    """Resolve simple ${VAR} references inside .env strings."""
    raw = value.strip()
    if raw == "${HF_TOKEN}":
        return hf_token
    if raw.startswith("${") and raw.endswith("}"):
        var_name = raw[2:-1]
        return os.environ.get(var_name, "")
    return raw


def provider_base_url(provider: str) -> str:
    """Map logical provider names to OpenAI-compatible base URLs."""
    mapping = {
        "groq": "https://api.groq.com/openai/v1",
        "together": "https://api.together.xyz/v1",
        "openrouter": "https://openrouter.ai/api/v1",
        "hf_router": "https://router.huggingface.co/v1",
        "hf": "https://router.huggingface.co/v1",
        "mistral": "https://api.mistral.ai/v1",
    }
    return mapping.get(provider.lower(), provider)


class Settings(BaseSettings):
    """Central runtime settings validated with Pydantic v2."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "development"
    app_name: str = "nse-mcp-assistant"
    app_host: str = "0.0.0.0"  # noqa: S104
    app_port: int = 8000
    log_level: str = "INFO"
    log_json: bool = True
    cors_origins: str = (
        "http://localhost:8000,http://localhost:8080,"
        "http://localhost:4200,tauri://localhost,http://tauri.localhost"
    )

    # Stateful infrastructure (no embedded databases permitted)
    database_url: str = "postgresql+asyncpg://nse:nse_dev_password@localhost:5432/nse_assistant"
    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection_tools: str = "nse_mcp_tools"
    qdrant_collection_symbols: str = "nse_symbols"

    # NSE MCP servers
    nse_mcp_bhavcopy_url: str = "https://mcp.nseindia.in/bhavcopy/cm/mcp"
    nse_mcp_cmmkt_url: str = "https://mcp.nseindia.in/cmmkt/mcp"
    nse_mcp_transport: Literal["auto", "streamable_http", "sse"] = "auto"
    nse_mcp_timeout_s: float = 25.0
    nse_mcp_manifest_ttl_s: int = 3600
    nse_mcp_max_retries: int = 3
    nse_mcp_replay_mode: bool = False
    nse_mcp_replay_dir: Path = Path("tests/fixtures/nse_mcp")

    # Public LLM primary / secondary
    primary_llm_provider: str = "hf_router"
    primary_llm_model: str = "meta-llama/Llama-3.3-70B-Instruct"
    primary_llm_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))

    secondary_llm_provider: str = "hf_router"
    secondary_llm_model: str = "Qwen/Qwen2.5-72B-Instruct"
    secondary_llm_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))

    groq_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    together_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    openrouter_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    mistral_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    hf_token: SecretStr = Field(default_factory=lambda: SecretStr(""))

    # Reviewer private endpoints (last resort only, untrusted)
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: SecretStr = Field(default_factory=lambda: SecretStr("not-needed"))
    llm_endpoints: str = ""
    llm_cooldown_seconds: int = 60
    llm_health_probe_interval_s: int = 30
    llm_health_probe_timeout_s: float = 5.0

    # LLM policy & budgets
    llm_max_retries: int = 3
    llm_request_timeout_s: float = 45.0
    llm_total_budget_s: float = 90.0
    llm_temperature: float = 0.0
    llm_seed: int = 42
    llm_max_tokens: int = 1200

    # Embedder
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_enabled: bool = False
    embedding_dim: int = 384

    # Guardrails & rate limiting
    rate_limit_requests_per_minute: int = 30
    rate_limit_burst: int = 10
    numeric_verify_tolerance: float = 0.05
    strict_fail_closed: bool = True

    # Observability
    otel_enabled: bool = True
    otel_service_name: str = "nse-mcp-assistant-api"
    otel_exporter_otlp_endpoint: str = "http://tempo:4317"
    otel_exporter_otlp_insecure: bool = True
    metrics_enabled: bool = True

    # Benchmark worker
    eval_stream_key: str = "eval:jobs"
    eval_consumer_group: str = "eval-workers"
    eval_output_dir: Path = Path("data/eval/runs")

    reference_date_override: str = ""

    @field_validator("database_url")
    @classmethod
    def forbid_embedded_databases(cls, value: str) -> str:
        lowered = value.lower()
        for banned in ("sqlite", "duckdb", "tinydb", "aiosqlite"):
            if banned in lowered:
                raise ValueError(
                    f"Embedded database '{banned}' is prohibited; use PostgreSQL in Docker."
                )
        return value

    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    def _resolve_provider_key(self, provider: str, explicit_key: SecretStr) -> str:
        hf = self.hf_token.get_secret_value()
        expanded = _expand_env_ref(explicit_key.get_secret_value(), hf)
        if expanded:
            return expanded
        key_map = {
            "groq": self.groq_api_key.get_secret_value(),
            "together": self.together_api_key.get_secret_value(),
            "openrouter": self.openrouter_api_key.get_secret_value(),
            "mistral": self.mistral_api_key.get_secret_value(),
            "hf_router": hf,
            "hf": hf,
        }
        return key_map.get(provider.lower(), "")

    def build_fallback_chain(self) -> list[EndpointSpec]:
        """Build ordered chain: primary public -> secondary public -> private endpoints."""
        chain: list[EndpointSpec] = []

        if self.primary_llm_provider and self.primary_llm_model:
            p_key = self._resolve_provider_key(self.primary_llm_provider, self.primary_llm_api_key)
            if p_key:
                chain.append(
                    EndpointSpec(
                        endpoint_id=f"primary:{self.primary_llm_provider}:{self.primary_llm_model}",
                        provider=self.primary_llm_provider,
                        base_url=provider_base_url(self.primary_llm_provider),
                        model=self.primary_llm_model,
                        api_key=SecretStr(p_key),
                        trust_tier="public_api",
                    )
                )

        if self.secondary_llm_provider and self.secondary_llm_model:
            s_key = self._resolve_provider_key(
                self.secondary_llm_provider, self.secondary_llm_api_key
            )
            if s_key:
                spec_id = f"secondary:{self.secondary_llm_provider}:{self.secondary_llm_model}"
                if not any(
                    c.model == self.secondary_llm_model
                    and c.base_url == provider_base_url(self.secondary_llm_provider)
                    for c in chain
                ):
                    chain.append(
                        EndpointSpec(
                            endpoint_id=spec_id,
                            provider=self.secondary_llm_provider,
                            base_url=provider_base_url(self.secondary_llm_provider),
                            model=self.secondary_llm_model,
                            api_key=SecretStr(s_key),
                            trust_tier="public_api",
                        )
                    )

        seen_private: set[tuple[str, str]] = set()
        if self.llm_endpoints.strip():
            for idx, raw_pair in enumerate(self.llm_endpoints.split(","), start=1):
                entry = raw_pair.strip()
                if not entry or "|" not in entry:
                    continue
                url, model = entry.split("|", 1)
                url = url.strip().rstrip("/")
                model = model.strip()
                if not url or not model:
                    continue
                pair_key = (url, model)
                if pair_key in seen_private:
                    continue
                seen_private.add(pair_key)
                chain.append(
                    EndpointSpec(
                        endpoint_id=f"private-{idx}:{url}|{model}",
                        provider="openai_compat",
                        base_url=url,
                        model=model,
                        api_key=self.llm_api_key,
                        trust_tier="untrusted_last_resort",
                    )
                )
        elif self.llm_base_url and self.llm_model:
            chain.append(
                EndpointSpec(
                    endpoint_id=f"private-1:{self.llm_base_url.rstrip('/')}|{self.llm_model}",
                    provider="openai_compat",
                    base_url=self.llm_base_url.rstrip("/"),
                    model=self.llm_model,
                    api_key=self.llm_api_key,
                    trust_tier="untrusted_last_resort",
                )
            )

        return chain


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime Settings instance."""
    return Settings()
