"""Additional unit tests boosting coverage across orchestrator, planner, dates, storage, and LLM."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import SecretStr
from src.agent.analytics import build_analytics
from src.agent.dates import get_reference_date, resolve_date_window
from src.agent.orchestrator import AssistantOrchestrator
from src.agent.planner import build_query_plan
from src.config import EndpointSpec, Settings
from src.guardrails.rate_limit import RedisRateLimiter
from src.llm.client import LLMResponse, OpenAICompatibleLLMClient
from src.llm.cooldown import InMemoryCooldownStore, RedisCooldownStore
from src.llm.router import FallbackLLMRouter
from src.mcp_client.client import NSEMCPManager
from src.schemas import AskRequest
from src.storage.repository import InMemoryAuditRepository
from src.storage.vector_store import QdrantToolIndex, _hashed_embedding


@pytest.mark.parametrize(
    ("text", "expected_mode"),
    [
        ("RELIANCE live price today", "live"),
        ("TCS close on 15-08-2024", "single"),
        ("INFY close on 31 Dec 2024", "single"),
        ("HDFCBANK from 2024-01-01 to 2024-06-30", "range"),
        ("SBIN last year", "range"),
        ("TCS last month", "range"),
        ("INFY last week", "range"),
        ("WIPRO YTD", "range"),
        ("RELIANCE 52-week high", "range"),
        ("TCS yesterday", "single"),
        ("INFY in 2024", "range"),
        ("RELIANCE price", "unspecified"),
    ],
)
def test_date_window_all_formats(text: str, expected_mode: str) -> None:
    ref = date(2026, 12, 30)
    assert resolve_date_window(text, reference_date=ref).mode == expected_mode
    assert get_reference_date("2025-01-15") == date(2025, 1, 15)


@pytest.mark.parametrize(
    ("question", "expected_intent"),
    [
        ("What is the data freshness status?", "status"),
        ("Compare Nifty 50 and Nifty Bank over 6 months", "compare_indices"),
        ("How did RELIANCE perform vs Nifty 50?", "stock_vs_index"),
        ("What is Nifty 50 P/E valuation over 24 months?", "index_valuation"),
        ("What is NIFTY 50 live quote today?", "index_live"),
        ("Show Nifty 50 performance as of 2024-12-31", "index_performance"),
        ("What was the market breadth on 2024-12-31?", "market_breadth"),
        ("What was the market mood on 2024-12-31?", "market_mood"),
        ("Show top 5 sectoral index gainers over 1 month", "index_movers"),
        ("Show top 5 most traded stocks by volume on 2024-12-31", "top_by_volume"),
        ("Show top 5 gainers on 2024-12-31", "top_movers_historical"),
        ("Show top 5 gainers today", "market_movers_live"),
        ("Latest quotes for RELIANCE, TCS, INFY", "bulk_quote"),
        ("Compare TCS and INFY on 2024-12-31", "multi_symbol_date_lookup"),
        ("Compare TCS, INFY, WIPRO over 6 months", "compare_stocks"),
        ("Corporate actions for INFY", "corporate_actions"),
        ("What is TCS 52-week high and low?", "week_52_high_low"),
        ("What is HINDALCO 50-day moving average?", "moving_average"),
        ("How volatile is TATASTEEL over 30 days?", "volatility"),
        ("Analyse ICICIBANK volume over 30 days", "volume_analysis"),
        ("What is RELIANCE live quote today?", "live_quote"),
        ("What was RELIANCE return in 2024?", "single_symbol_range"),
        ("How has Infosys performed?", "price_performance"),
        ("Show growth for RELIANCE", "bulk_quote"),
    ],
)
def test_planner_covers_all_intents(question: str, expected_intent: str) -> None:
    plan = build_query_plan(question, reference_date_str="2026-12-30")
    assert plan.intent == expected_intent


@pytest.mark.asyncio
async def test_orchestrator_catches_hallucinated_number_and_output_advice() -> None:
    cfg = Settings(
        nse_mcp_replay_mode=True,
        nse_mcp_replay_dir=Path("tests/fixtures/nse_mcp"),
        reference_date_override="2026-12-30",
    )
    repo = InMemoryAuditRepository()
    mcp = NSEMCPManager(cfg, repo)
    await mcp.initialize_manifests()

    # Fake LLM that hallucinates a wrong close price (9999.99 instead of 1215.45)
    class HallucinatingClient:
        def __init__(self, spec: EndpointSpec) -> None:
            self.spec = spec

        async def generate(self, prompt: str, **kwargs: object) -> LLMResponse:
            return LLMResponse(
                content="RELIANCE closed at 9999.99 INR on 2024-12-31.",
                provider="mock",
                model="mock-hallucinator",
                endpoint_id=self.spec.endpoint_id,
                trust_tier="public_api",
                latency_ms=5.0,
            )

        async def probe(self, timeout_s: float = 5.0) -> tuple[bool, float | None, str | None]:
            return True, 1.0, None

    ep = EndpointSpec(
        endpoint_id="m1",
        provider="mock",
        base_url="https://mock",
        model="mock-hallucinator",
        api_key=SecretStr("x"),
    )
    router = FallbackLLMRouter(
        [ep],
        InMemoryCooldownStore(),
        cfg,
        client_factory=lambda s: HallucinatingClient(s),  # type: ignore[arg-type,return-value]
    )
    orch = AssistantOrchestrator(cfg, mcp, router, repo)
    resp = await orch.handle_ask(
        AskRequest(question="What was RELIANCE's close on 2024-12-31?", use_llm=True)
    )
    assert "9999.99" not in resp.answer
    assert "1215.45" in resp.answer
    assert any(v.reason_code == "NUMERIC_UNVERIFIED" for v in resp.guardrail_verdicts)

    # Fake LLM that injects investment advice into output.
    class AdvisingClient:
        def __init__(self, spec: EndpointSpec) -> None:
            self.spec = spec

        async def generate(self, prompt: str, **kwargs: object) -> LLMResponse:
            return LLMResponse(
                content=(
                    "RELIANCE closed at 1215.45 INR on 2024-12-31. You should buy RELIANCE now!"
                ),
                provider="mock",
                model="mock-advisor",
                endpoint_id=self.spec.endpoint_id,
                trust_tier="public_api",
                latency_ms=5.0,
            )

        async def probe(self, timeout_s: float = 5.0) -> tuple[bool, float | None, str | None]:
            return True, 1.0, None

    router2 = FallbackLLMRouter(
        [ep],
        InMemoryCooldownStore(),
        cfg,
        client_factory=lambda s: AdvisingClient(s),  # type: ignore[arg-type,return-value]
    )
    orch2 = AssistantOrchestrator(cfg, mcp, router2, repo)
    resp2 = await orch2.handle_ask(
        AskRequest(question="What was RELIANCE's close on 2024-12-31?", use_llm=True)
    )
    assert resp2.confidence == "none"
    assert any(r.reason_code == "OUTPUT_POLICY_VIOLATION" for r in resp2.refusals)


@pytest.mark.asyncio
async def test_orchestrator_rate_limit_and_llm_planner_blocks_force_gc() -> None:
    cfg = Settings(
        nse_mcp_replay_mode=True,
        nse_mcp_replay_dir=Path("tests/fixtures/nse_mcp"),
    )
    repo = InMemoryAuditRepository()
    mcp = NSEMCPManager(cfg, repo)
    await mcp.initialize_manifests()

    mock_redis = AsyncMock()
    mock_redis.incr.return_value = 999
    limiter = RedisRateLimiter(mock_redis, requests_per_minute=1, burst=0)
    router = FallbackLLMRouter([], InMemoryCooldownStore(), cfg)
    orch = AssistantOrchestrator(cfg, mcp, router, repo, rate_limiter=limiter)
    rl_resp = await orch.handle_ask(
        AskRequest(question="What was RELIANCE's close on 2024-12-31?", use_llm=False),
        client_ip="1.2.3.4",
    )
    assert rl_resp.refusals[0].reason_code == "RATE_LIMITED"

    # LLM planner attempting disallowed admin tool force_gc must be blocked.
    class DisallowedToolPlanner:
        def __init__(self, spec: EndpointSpec) -> None:
            self.spec = spec

        async def generate(self, prompt: str, **kwargs: object) -> LLMResponse:
            return LLMResponse(
                content='{"tool_name": "force_gc", "arguments": {}}',
                parsed_json={"tool_name": "force_gc", "arguments": {}},
                provider="mock",
                model="mock-p",
                endpoint_id=self.spec.endpoint_id,
                trust_tier="public_api",
                latency_ms=4.0,
            )

        async def probe(self, timeout_s: float = 5.0) -> tuple[bool, float | None, str | None]:
            return True, 1.0, None

    ep = EndpointSpec(endpoint_id="mp", provider="mock", base_url="https://mock", model="mock-p")
    router_p = FallbackLLMRouter(
        [ep],
        InMemoryCooldownStore(),
        cfg,
        client_factory=lambda s: DisallowedToolPlanner(s),  # type: ignore[arg-type,return-value]
    )
    orch_p = AssistantOrchestrator(cfg, mcp, router_p, repo)
    blocked = await orch_p.handle_ask(AskRequest(question="Please tell me the stock details"))
    assert blocked.refusals[0].reason_code == "DISALLOWED_TOOL"


@pytest.mark.asyncio
async def test_redis_cooldown_vector_store_and_client_probe() -> None:
    mock_redis = AsyncMock()
    mock_redis.exists.return_value = 1
    mock_redis.ttl.return_value = 42
    mock_redis.get.return_value = '{"status": "healthy"}'
    store = RedisCooldownStore(mock_redis)
    assert await store.is_in_cooldown("ep1") is True
    assert await store.remaining_seconds("ep1") == 42
    await store.set_cooldown("ep1", 60, "err")
    await store.clear_cooldown("ep1")
    await store.set_health("ep1", {"status": "healthy"})
    assert (await store.get_health("ep1")) == {"status": "healthy"}

    vec = _hashed_embedding("get_ltp_by_date close price", dim=384)
    assert len(vec) == 384 and any(v != 0.0 for v in vec)
    cfg = Settings(qdrant_url="http://127.0.0.1:6333", embedding_enabled=False)
    idx = QdrantToolIndex(cfg)
    mock_qc = AsyncMock()
    mock_qc.get_collections.return_value = MagicMock(collections=[])
    mock_qc.query_points.return_value = MagicMock(
        points=[MagicMock(score=0.9, payload={"name": "get_ltp_by_date"})]
    )
    idx._client = mock_qc
    assert await idx.ping() is True
    assert (
        await idx.index_tools(
            [{"server": "s", "name": "t", "description": "d", "input_schema": {}}]
        )
        == 1
    )
    assert await idx.index_symbols({"TCS": ["tcs"]}) == 1
    hits = await idx.search_tools("tcs")
    assert len(hits) == 1
    await idx.close()

    # Probe happy path on OpenAICompatibleLLMClient
    spec = EndpointSpec(
        endpoint_id="p", provider="openai_compat", base_url="http://x/v1", model="m"
    )
    http_mock = AsyncMock()
    http_mock.get.return_value = MagicMock(status_code=200)
    ok, ms, err = await OpenAICompatibleLLMClient(spec, http_client=http_mock).probe()
    assert ok is True and ms is not None and err is None


def test_analytics_live_quote_index_live_and_moving_average() -> None:
    live_res = [
        {
            "server": "replay://cmmkt",
            "tool": "cm_get_stock_quote",
            "arguments": {"symbol": "RELIANCE"},
            "payload": {
                "updatedAt": "2026-12-30T05:04:26Z",
                "stock": {"lastTradedPrice": 1229.3, "change": 7.8, "perChange": 0.64},
            },
            "raw_hash": "sha256:1",
            "as_of": "2026-12-30",
            "fetched_at": "2026-12-30T05:04:26Z",
        }
    ]
    b1 = build_analytics("live_quote", live_res)
    assert "1229.3" in b1.deterministic_answer

    idx_res = [
        {
            "server": "replay://cmmkt",
            "tool": "cm_get_index_quote",
            "arguments": {"indexName": "NIFTY 50"},
            "payload": {
                "nseTimestamp": "30-Dec-2026 10:34:34",
                "index": {
                    "indexName": "NIFTY 50",
                    "last": 25399.2,
                    "change": 124.35,
                    "percChange": 0.49,
                },
            },
            "raw_hash": "sha256:2",
            "as_of": "2026-12-30",
            "fetched_at": "2026-12-30T05:04:26Z",
        }
    ]
    b2 = build_analytics("index_live", idx_res)
    assert "25399.2" in b2.deterministic_answer

    ma_res = [
        {
            "server": "replay://bhavcopy",
            "tool": "moving_average",
            "arguments": {"symbol": "HINDALCO", "days": 50},
            "payload": {"data": 915.761},
            "raw_hash": "sha256:3",
            "as_of": "2026-12-30",
            "fetched_at": "2026-12-30T05:04:26Z",
        }
    ]
    b3 = build_analytics("moving_average", ma_res)
    assert "915.76" in b3.deterministic_answer

    cmp_res = [
        {
            "server": "replay://bhavcopy",
            "tool": "compare_stocks",
            "arguments": {"symbols": ["TCS", "INFY"], "months": 6},
            "payload": {
                "to_date": "2026-12-30",
                "stocks": [
                    {"symbol": "TCS", "return_pct": 21.62, "max_drawdown": 17.84},
                    {"symbol": "INFY", "return_pct": 8.81, "max_drawdown": 16.69},
                ],
            },
            "raw_hash": "sha256:4",
            "as_of": "2026-12-30",
            "fetched_at": "2026-12-30T05:04:26Z",
        }
    ]
    b4 = build_analytics("compare_stocks", cmp_res)
    assert "21.62" in b4.deterministic_answer and "17.84" in b4.deterministic_answer


@pytest.mark.asyncio
async def test_router_probe_all_health_snapshot_and_postgres_repo_mocked() -> None:
    from src.evaluation.worker import _ensure_group
    from src.schemas import GuardrailVerdictRecord
    from src.storage.database import DatabaseManager
    from src.storage.repository import PostgresAuditRepository

    settings = Settings(llm_cooldown_seconds=30)
    ep_ok = EndpointSpec(
        endpoint_id="ok1", provider="openai_compat", base_url="http://ok/v1", model="m-ok"
    )
    ep_bad = EndpointSpec(
        endpoint_id="bad1", provider="openai_compat", base_url="http://bad/v1", model="m-bad"
    )

    class ProbeClient:
        def __init__(self, spec: EndpointSpec) -> None:
            self.spec = spec

        async def generate(self, prompt: str, **kwargs: object) -> LLMResponse:
            raise AssertionError("not called")

        async def probe(self, timeout_s: float = 5.0) -> tuple[bool, float | None, str | None]:
            ok = self.spec.endpoint_id == "ok1"
            return (ok, 4.2, None if ok else "down")

    router = FallbackLLMRouter(
        [ep_ok, ep_bad],
        InMemoryCooldownStore(),
        settings,
        client_factory=lambda s: ProbeClient(s),  # type: ignore[arg-type,return-value]
    )
    probed = await router.probe_all()
    assert len(probed) == 2
    assert probed[0].status == "healthy" and probed[1].status == "cooldown"
    snap = await router.health_snapshot()
    assert len(snap) == 2 and snap[0].status == "healthy"

    # Worker group helper handles BUSYGROUP idempotently
    fake_redis = AsyncMock()
    fake_redis.xgroup_create.side_effect = RuntimeError(
        "BUSYGROUP Consumer Group name already exists"
    )
    await _ensure_group(fake_redis, "eval:jobs", "eval-workers")

    # PostgresAuditRepository write paths with mocked async session context
    mock_session = AsyncMock()
    mock_session.add = MagicMock()
    mock_ctx = AsyncMock()
    mock_ctx.__aenter__.return_value = mock_session
    mock_ctx.__aexit__.return_value = None
    fake_db = MagicMock(spec=DatabaseManager)
    fake_db.session.return_value = mock_ctx
    pg_repo = PostgresAuditRepository(fake_db)
    await pg_repo.save_question("r1", "test question", "127.0.0.1")
    await pg_repo.save_provenance(
        "r1",
        "https://mcp",
        "get_ltp_by_date",
        {"symbol": "TCS"},
        {},
        {"data": 4000},
        200,
        12.0,
        "sha256:x",
    )
    await pg_repo.save_guardrail_verdict(
        "r1",
        GuardrailVerdictRecord(
            stage="input", control_name="clf", verdict="allow", reason_code="ALLOWED"
        ),
    )
    await pg_repo.save_eval_run("run1", "mock", "m1", {}, {}, "completed", [{"question_id": "E01"}])
    assert mock_session.commit.call_count == 4


@pytest.mark.asyncio
async def test_manifest_cache_and_generic_analytics_coverage() -> None:
    import json

    mock_redis = AsyncMock()
    cached_payload = json.dumps(
        [
            {
                "server_name": "bhavcopy",
                "server_url": "https://mcp.nseindia.in/bhavcopy/cm/mcp",
                "name": "get_market_breadth",
                "description": "breadth",
                "input_schema": {"type": "object"},
            }
        ]
    )
    mock_redis.get.return_value = cached_payload
    cfg = Settings(nse_mcp_replay_mode=False)
    repo = InMemoryAuditRepository()
    mgr = NSEMCPManager(cfg, repo, redis=mock_redis)
    entries = await mgr.initialize_manifests()
    assert len(entries) == 1
    assert mgr.manifest_dicts()[0]["name"] == "get_market_breadth"

    # Generic analytics over real market breadth + corporate actions + error response
    b_err = build_analytics(
        "market_breadth",
        [{"tool": "get_market_breadth", "arguments": {}, "payload": {"error": "down"}}],
    )
    assert b_err.confidence == "none"

    b_ca = build_analytics(
        "corporate_actions",
        [
            {
                "server": "replay://bhavcopy",
                "tool": "get_corporate_actions",
                "arguments": {"symbol": "WIPRO"},
                "payload": {
                    "actions": [
                        {
                            "exDate": "2024-12-03",
                            "actionType": "BONUS",
                            "purpose": "Bonus 1:1",
                            "adjustmentFactor": 0.5,
                        }
                    ]
                },
                "raw_hash": "sha256:z",
                "as_of": "2024-12-03",
                "fetched_at": "2026-12-30T00:00:00Z",
            }
        ],
    )
    assert "BONUS" in b_ca.deterministic_answer
