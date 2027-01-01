"""FastAPI application entrypoint with lifespan-managed Postgres, Redis, Qdrant, MCP, and LLM."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.asyncio import Redis

from src import __version__
from src.agent.orchestrator import AssistantOrchestrator
from src.agent.symbols import SYMBOL_ALIASES
from src.config import Settings, get_settings
from src.guardrails.rate_limit import RedisRateLimiter
from src.llm.cooldown import InMemoryCooldownStore, RedisCooldownStore
from src.llm.router import FallbackLLMRouter
from src.mcp_client.client import NSEMCPManager
from src.observability.logging import configure_logging, get_logger
from src.observability.tracing import init_tracing, instrument_fastapi_app
from src.schemas import (
    AskRequest,
    AskResponse,
    AuditRecord,
    EvalJobRequest,
    EvalJobStatus,
    HealthResponse,
    ReadyResponse,
)
from src.storage.database import DatabaseManager
from src.storage.repository import InMemoryAuditRepository, PostgresAuditRepository
from src.storage.vector_store import QdrantToolIndex

logger = get_logger(__name__)
_STATIC_INDEX = Path(__file__).parent / "static" / "index.html"


class AppState:
    """Typed container attached to app.state."""

    settings: Settings
    db: DatabaseManager | None = None
    redis: Redis | None = None
    qdrant: QdrantToolIndex | None = None
    audit_repo: Any
    mcp_manager: NSEMCPManager
    llm_router: FallbackLLMRouter
    orchestrator: AssistantOrchestrator
    probe_stop: asyncio.Event
    probe_task: asyncio.Task[None] | None = None


def create_app(
    settings: Settings | None = None,
    *,
    test_mode: bool = False,
) -> FastAPI:
    """Build configured FastAPI instance (supports isolated test_mode without Docker services)."""
    cfg = settings or get_settings()
    configure_logging(level=cfg.log_level, json_logs=cfg.log_json)

    state = AppState()
    state.settings = cfg
    state.probe_stop = asyncio.Event()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if test_mode:
            state.audit_repo = InMemoryAuditRepository()
            cooldowns = InMemoryCooldownStore()
            state.mcp_manager = NSEMCPManager(cfg, state.audit_repo, redis=None)
            await state.mcp_manager.initialize_manifests()
            state.llm_router = FallbackLLMRouter(cfg.build_fallback_chain(), cooldowns, cfg)
            state.orchestrator = AssistantOrchestrator(
                settings=cfg,
                mcp_manager=state.mcp_manager,
                llm_router=state.llm_router,
                audit_repo=state.audit_repo,
                rate_limiter=None,
            )
            app.state.container = state
            yield
            return

        init_tracing(cfg)
        state.db = DatabaseManager.from_settings(cfg)
        state.redis = Redis.from_url(cfg.redis_url, decode_responses=True)
        state.qdrant = QdrantToolIndex(cfg)
        state.audit_repo = PostgresAuditRepository(state.db)

        cooldowns_prod = RedisCooldownStore(state.redis)
        rate_limiter = RedisRateLimiter(
            state.redis,
            requests_per_minute=cfg.rate_limit_requests_per_minute,
            burst=cfg.rate_limit_burst,
        )
        state.mcp_manager = NSEMCPManager(cfg, state.audit_repo, redis=state.redis)
        await state.mcp_manager.initialize_manifests()

        # Index discovered tool manifests & NSE symbol aliases into Qdrant (non-fatal on cold boot).
        try:
            await state.qdrant.index_tools(state.mcp_manager.manifest_dicts())
            await state.qdrant.index_symbols(SYMBOL_ALIASES)
        except Exception as exc:
            logger.warning("qdrant_startup_index_skipped", error=str(exc))

        state.llm_router = FallbackLLMRouter(cfg.build_fallback_chain(), cooldowns_prod, cfg)
        state.orchestrator = AssistantOrchestrator(
            settings=cfg,
            mcp_manager=state.mcp_manager,
            llm_router=state.llm_router,
            audit_repo=state.audit_repo,
            rate_limiter=rate_limiter,
        )
        state.probe_task = asyncio.create_task(state.llm_router.run_probe_loop(state.probe_stop))
        app.state.container = state
        logger.info("api_started", version=__version__, env=cfg.app_env)
        try:
            yield
        finally:
            state.probe_stop.set()
            if state.probe_task is not None:
                state.probe_task.cancel()
            if state.qdrant is not None:
                await state.qdrant.close()
            if state.redis is not None:
                await state.redis.aclose()
            if state.db is not None:
                await state.db.close()

    app = FastAPI(
        title="NSE MCP Assistant",
        version=__version__,
        description=(
            "Provenance-verified, guardrail-hardened plain-English assistant over the "
            "official NSE India MCP servers."
        ),
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list(),
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization"],
    )
    if not test_mode and cfg.otel_enabled and cfg.app_env != "test":
        instrument_fastapi_app(app, cfg)

    @app.get("/", include_in_schema=False)
    async def demo_ui() -> Response:
        if _STATIC_INDEX.exists():
            return FileResponse(_STATIC_INDEX, media_type="text/html; charset=utf-8")
        return JSONResponse({"service": cfg.app_name, "docs": "/docs"})

    @app.get("/healthz", response_model=HealthResponse, tags=["ops"])
    async def healthz(request: Request) -> HealthResponse:
        c: AppState = request.app.state.container
        endpoints = await c.llm_router.health_snapshot()
        mcp_list = list(c.mcp_manager.server_health.values())
        mcp_ok = any(s.status in {"ok", "replay"} for s in mcp_list)
        status = "ok" if mcp_ok else "degraded"
        return HealthResponse(
            status=status,
            service=cfg.app_name,
            version=__version__,
            mcp_servers=mcp_list,
            llm_endpoints=endpoints,
            timestamp=datetime.now(UTC).isoformat(),
        )

    @app.get("/readyz", response_model=ReadyResponse, tags=["ops"])
    async def readyz(request: Request) -> Response:
        c: AppState = request.app.state.container
        checks: dict[str, str] = {}
        if c.db is not None:
            checks["postgres"] = "ok" if await c.db.ping() else "error"
        else:
            checks["postgres"] = "skipped_test_mode"

        if c.redis is not None:
            try:
                await c.redis.ping()
                checks["redis"] = "ok"
            except Exception:
                checks["redis"] = "error"
        else:
            checks["redis"] = "skipped_test_mode"

        if c.qdrant is not None:
            checks["qdrant"] = "ok" if await c.qdrant.ping() else "error"
        else:
            checks["qdrant"] = "skipped_test_mode"

        ready = all(v in {"ok", "skipped_test_mode"} for v in checks.values())
        payload = ReadyResponse(
            ready=ready,
            checks=checks,
            timestamp=datetime.now(UTC).isoformat(),
        )
        return JSONResponse(
            status_code=200 if ready else 503,
            content=payload.model_dump(mode="json"),
        )

    @app.get("/metrics", include_in_schema=False)
    async def metrics() -> Response:
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/ask", response_model=AskResponse, tags=["assistant"])
    async def ask(payload: AskRequest, request: Request) -> AskResponse:
        c: AppState = request.app.state.container
        client_ip = request.client.host if request.client else ""
        return await c.orchestrator.handle_ask(payload, client_ip=client_ip)

    @app.get("/audit/{request_id}", response_model=AuditRecord, tags=["audit"])
    async def get_audit(request_id: str, request: Request) -> AuditRecord:
        c: AppState = request.app.state.container
        record: AuditRecord | None = await c.audit_repo.get_audit(request_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Audit record not found.")
        return record

    @app.post("/eval/jobs", response_model=EvalJobStatus, status_code=202, tags=["evaluation"])
    async def enqueue_eval_job(payload: EvalJobRequest, request: Request) -> EvalJobStatus:
        c: AppState = request.app.state.container
        if c.redis is None:
            raise HTTPException(status_code=503, detail="Redis queue unavailable.")
        job_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()
        status_key = f"eval:job:{job_id}"
        await c.redis.hset(
            status_key,
            mapping={
                "status": "queued",
                "models": json.dumps(payload.models),
                "progress": "{}",
                "created_at": now,
                "updated_at": now,
            },
        )
        await c.redis.expire(status_key, 86400 * 7)
        await c.redis.xadd(
            cfg.eval_stream_key,
            {
                "job_id": job_id,
                "models": json.dumps(payload.models),
                "question_limit": str(payload.question_limit or ""),
                "use_replay": "true" if payload.use_replay else "false",
                "seed": str(payload.seed),
            },
        )
        return EvalJobStatus(
            job_id=job_id,
            status="queued",
            models=payload.models,
            created_at=now,
            updated_at=now,
        )

    @app.get("/eval/jobs/{job_id}", response_model=EvalJobStatus, tags=["evaluation"])
    async def get_eval_job(job_id: str, request: Request) -> EvalJobStatus:
        c: AppState = request.app.state.container
        if c.redis is None:
            raise HTTPException(status_code=503, detail="Redis queue unavailable.")
        data = await c.redis.hgetall(f"eval:job:{job_id}")
        if not data:
            raise HTTPException(status_code=404, detail="Evaluation job not found.")
        return EvalJobStatus(
            job_id=job_id,
            status=data.get("status", "queued"),
            models=json.loads(data.get("models", "[]")),
            progress=json.loads(data.get("progress", "{}")),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            error=data.get("error"),
        )

    @app.get("/eval/questions", tags=["evaluation"])
    def list_eval_questions(category: str | None = None) -> dict[str, Any]:
        q_path = Path("tests/eval/questions.jsonl")
        a_path = Path("tests/eval/answers.jsonl")
        if not q_path.exists():
            return {"questions": [], "counts": {}}
        answers_map: dict[str, dict[str, Any]] = {}
        if a_path.exists():
            for line in a_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    item = json.loads(line)
                    answers_map[str(item["id"])] = item
        questions: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        for line in q_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            q = json.loads(line)
            cat = str(q.get("category", ""))
            counts[cat] = counts.get(cat, 0) + 1
            if category and cat != category:
                continue
            truth = answers_map.get(str(q["id"]), {})
            q["ground_truth"] = truth.get("ground_truth", q.get("expected_answer", {}))
            questions.append(q)
        return {"questions": questions, "counts": counts}

    @app.get("/eval/results", tags=["evaluation"])
    def list_eval_results() -> dict[str, Any]:
        runs_dir = Path(cfg.eval_output_dir)
        latest: dict[str, dict[str, Any]] = {}
        if runs_dir.exists():
            for summary_file in sorted(runs_dir.glob("*/summary.json")):
                try:
                    data = json.loads(summary_file.read_text(encoding="utf-8"))
                    sem_file = summary_file.parent / "semantic_summary.json"
                    if sem_file.exists():
                        data["semantic"] = json.loads(sem_file.read_text(encoding="utf-8"))
                    latest[str(data["model"])] = data
                except (OSError, ValueError, KeyError) as exc:
                    logger.warning(
                        "eval_summary_read_failed",
                        path=str(summary_file),
                        error=str(exc),
                    )
        return {"runs": list(latest.values())}

    @app.get("/config/links", tags=["ops"])
    async def service_links() -> dict[str, Any]:
        api_port = os.environ.get("API_HOST_PORT", "8000")
        caddy_port = os.environ.get("CADDY_HOST_PORT", "8080")
        grafana_port = os.environ.get("GRAFANA_HOST_PORT", "3000")
        prom_port = os.environ.get("PROMETHEUS_HOST_PORT", "9090")
        tempo_port = os.environ.get("TEMPO_HTTP_HOST_PORT", "3200")
        loki_port = os.environ.get("LOKI_HOST_PORT", "3100")
        return {
            "api_docs": f"http://localhost:{api_port}/docs",
            "api_metrics": f"http://localhost:{api_port}/metrics",
            "proxy": f"http://localhost:{caddy_port}",
            "grafana": f"http://localhost:{grafana_port}/d/nse-mcp-assistant-overview",
            "grafana_explore_loki": f"http://localhost:{grafana_port}/explore",
            "prometheus": f"http://localhost:{prom_port}",
            "tempo": f"http://localhost:{tempo_port}/ready",
            "loki": f"http://localhost:{loki_port}/ready",
        }

    return app


app = create_app()
