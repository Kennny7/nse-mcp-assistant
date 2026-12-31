"""Redis Streams worker executing long-running evaluation jobs asynchronously."""

from __future__ import annotations

import asyncio
import contextlib
import json
import signal
from datetime import UTC, datetime

from redis.asyncio import Redis

from src.config import get_settings
from src.evaluation.harness import run_evaluation
from src.observability.logging import configure_logging, get_logger
from src.storage.database import DatabaseManager
from src.storage.repository import PostgresAuditRepository

logger = get_logger(__name__)


async def _ensure_group(redis: Redis, stream: str, group: str) -> None:
    try:
        await redis.xgroup_create(stream, group, id="0", mkstream=True)
    except Exception as exc:
        if "BUSYGROUP" not in str(exc):
            raise


async def run_worker() -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.log_json)
    redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
    db = DatabaseManager.from_settings(settings)
    repo = PostgresAuditRepository(db)

    stream = settings.eval_stream_key
    group = settings.eval_consumer_group
    consumer = "worker-1"
    await _ensure_group(redis, stream, group)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    logger.info("eval_worker_started", stream=stream, group=group)
    try:
        while not stop.is_set():
            entries = await redis.xreadgroup(
                groupname=group,
                consumername=consumer,
                streams={stream: ">"},
                count=1,
                block=2000,
            )
            if not entries:
                continue
            for stream_entry in entries:
                if not isinstance(stream_entry, (list, tuple)) or len(stream_entry) < 2:
                    continue
                messages = stream_entry[1]
                for msg in messages:
                    msg_id = str(msg[0])
                    fields: dict[str, str] = dict(msg[1]) if isinstance(msg[1], dict) else {}
                    job_id = fields.get("job_id", msg_id)
                    status_key = f"eval:job:{job_id}"
                    try:
                        models = json.loads(fields.get("models", "[]"))
                        limit_raw = fields.get("question_limit")
                        limit = int(limit_raw) if limit_raw else None
                        use_replay = fields.get("use_replay", "false").lower() == "true"
                        seed = int(fields.get("seed", "42"))
                        now = datetime.now(UTC).isoformat()
                        await redis.hset(
                            status_key,
                            mapping={"status": "running", "updated_at": now},
                        )
                        summaries = []
                        for model in models:
                            s = await run_evaluation(
                                settings=settings,
                                model_override=None if model == "deterministic" else model,
                                use_llm=(model != "deterministic"),
                                use_replay=use_replay,
                                question_limit=limit,
                                audit_repo=repo,
                                seed=seed,
                            )
                            summaries.append(s)
                        await redis.hset(
                            status_key,
                            mapping={
                                "status": "completed",
                                "progress": json.dumps({"summaries": summaries}),
                                "updated_at": datetime.now(UTC).isoformat(),
                            },
                        )
                        logger.info("eval_job_completed", job_id=job_id, models=models)
                    except Exception as exc:
                        logger.error("eval_job_failed", job_id=job_id, error=str(exc))
                        await redis.hset(
                            status_key,
                            mapping={
                                "status": "failed",
                                "error": str(exc)[:500],
                                "updated_at": datetime.now(UTC).isoformat(),
                            },
                        )
                    finally:
                        await redis.xack(stream, group, msg_id)
    finally:
        await redis.aclose()
        await db.close()


if __name__ == "__main__":
    asyncio.run(run_worker())
