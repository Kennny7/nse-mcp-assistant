"""Audit and provenance repository protocol + PostgreSQL & in-memory test implementations."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import select

from src.observability.logging import get_logger, redact_text, redact_value
from src.schemas import (
    AskResponse,
    AuditRecord,
    GuardrailVerdictRecord,
    ProvenanceLogRecord,
)
from src.storage.database import DatabaseManager
from src.storage.models import (
    EvaluationItemRow,
    EvaluationRunRow,
    GuardrailVerdictRow,
    ProvenanceRow,
    QuestionRow,
    ResponseRow,
)

logger = get_logger(__name__)


def _sha256_hex(text: str) -> str:
    return f"sha256:{hashlib.sha256(text.encode('utf-8')).hexdigest()}"


class AuditRepository(Protocol):
    """Contract for persisting questions, MCP provenance, verdicts, and responses."""

    async def save_question(
        self, request_id: str, normalised_text: str, client_ip: str = ""
    ) -> None: ...

    async def save_provenance(
        self,
        request_id: str,
        server_url: str,
        tool_name: str,
        arguments: dict[str, Any],
        raw_request: dict[str, Any],
        raw_response: dict[str, Any],
        http_status: int | None,
        duration_ms: float,
        raw_hash: str,
        as_of: str | None = None,
    ) -> None: ...

    async def save_guardrail_verdict(
        self, request_id: str, verdict: GuardrailVerdictRecord
    ) -> None: ...

    async def save_response(self, response: AskResponse) -> None: ...

    async def get_audit(self, request_id: str) -> AuditRecord | None: ...

    async def save_eval_run(
        self,
        run_id: str,
        model_provider: str,
        model_name: str,
        parameters: dict[str, Any],
        summary: dict[str, Any],
        status: str,
        items: list[dict[str, Any]],
    ) -> None: ...


class PostgresAuditRepository:
    """Production repository writing to PostgreSQL 16."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    async def save_question(
        self, request_id: str, normalised_text: str, client_ip: str = ""
    ) -> None:
        redacted = redact_text(normalised_text)
        row = QuestionRow(
            request_id=request_id,
            raw_hash=_sha256_hex(redacted),
            normalised_text=redacted,
            client_ip_hash=_sha256_hex(client_ip) if client_ip else "",
        )
        async with self._db.session() as session:
            session.add(row)
            await session.commit()

    async def save_provenance(
        self,
        request_id: str,
        server_url: str,
        tool_name: str,
        arguments: dict[str, Any],
        raw_request: dict[str, Any],
        raw_response: dict[str, Any],
        http_status: int | None,
        duration_ms: float,
        raw_hash: str,
        as_of: str | None = None,
    ) -> None:
        row = ProvenanceRow(
            request_id=request_id,
            server_url=server_url,
            tool_name=tool_name,
            arguments=redact_value(arguments),
            raw_request=redact_value(raw_request),
            raw_response=redact_value(raw_response),
            http_status=http_status,
            duration_ms=duration_ms,
            raw_hash=raw_hash,
            as_of=as_of,
        )
        async with self._db.session() as session:
            session.add(row)
            await session.commit()

    async def save_guardrail_verdict(
        self, request_id: str, verdict: GuardrailVerdictRecord
    ) -> None:
        row = GuardrailVerdictRow(
            request_id=request_id,
            stage=verdict.stage,
            control_name=verdict.control_name,
            verdict=verdict.verdict,
            reason_code=verdict.reason_code,
            details=redact_value(verdict.details),
        )
        async with self._db.session() as session:
            session.add(row)
            await session.commit()

    async def save_response(self, response: AskResponse) -> None:
        row = ResponseRow(
            request_id=response.request_id,
            answer=redact_text(response.answer),
            claims=[c.model_dump(mode="json") for c in response.claims],
            refusals=[r.model_dump(mode="json") for r in response.refusals],
            symbol_status=[s.model_dump(mode="json") for s in response.symbol_status],
            confidence=response.confidence,
            model_provider=response.model_provider,
            model_name=response.model_name,
            trust_tier=response.trust_tier,
            fallback_used=response.fallback_used,
            data_mode=response.data_mode,
            latency_ms=response.latency_ms,
            llm_latency_ms=response.llm_latency_ms,
        )
        async with self._db.session() as session:
            session.add(row)
            await session.commit()

    async def get_audit(self, request_id: str) -> AuditRecord | None:
        async with self._db.session() as session:
            q_stmt = select(QuestionRow).where(QuestionRow.request_id == request_id)
            q_row = (await session.execute(q_stmt)).scalar_one_or_none()
            if q_row is None:
                return None

            r_stmt = select(ResponseRow).where(ResponseRow.request_id == request_id)
            r_row = (await session.execute(r_stmt)).scalar_one_or_none()

            p_stmt = (
                select(ProvenanceRow)
                .where(ProvenanceRow.request_id == request_id)
                .order_by(ProvenanceRow.fetched_at.asc())
            )
            p_rows = (await session.execute(p_stmt)).scalars().all()

            g_stmt = (
                select(GuardrailVerdictRow)
                .where(GuardrailVerdictRow.request_id == request_id)
                .order_by(GuardrailVerdictRow.created_at.asc())
            )
            g_rows = (await session.execute(g_stmt)).scalars().all()

        response_dict: dict[str, Any] | None = None
        if r_row is not None:
            response_dict = {
                "answer": r_row.answer,
                "claims": r_row.claims,
                "refusals": r_row.refusals,
                "symbol_status": r_row.symbol_status,
                "confidence": r_row.confidence,
                "model_provider": r_row.model_provider,
                "model_name": r_row.model_name,
                "trust_tier": r_row.trust_tier,
                "fallback_used": r_row.fallback_used,
                "data_mode": r_row.data_mode,
                "latency_ms": r_row.latency_ms,
                "llm_latency_ms": r_row.llm_latency_ms,
                "created_at": r_row.created_at.isoformat(),
            }

        provenance = [
            ProvenanceLogRecord(
                id=p.id,
                server_url=p.server_url,
                tool_name=p.tool_name,
                arguments=p.arguments,
                raw_request=p.raw_request,
                raw_response=p.raw_response,
                http_status=p.http_status,
                duration_ms=p.duration_ms,
                raw_hash=p.raw_hash,
                as_of=p.as_of,
                fetched_at=p.fetched_at,
            )
            for p in p_rows
        ]
        verdicts = [
            GuardrailVerdictRecord(
                stage=g.stage,
                control_name=g.control_name,
                verdict=g.verdict,
                reason_code=g.reason_code,
                details=g.details,
            )
            for g in g_rows
        ]
        return AuditRecord(
            request_id=q_row.request_id,
            question_normalised=q_row.normalised_text,
            question_hash=q_row.raw_hash,
            created_at=q_row.created_at,
            response=response_dict,
            provenance=provenance,
            guardrail_verdicts=verdicts,
        )

    async def save_eval_run(
        self,
        run_id: str,
        model_provider: str,
        model_name: str,
        parameters: dict[str, Any],
        summary: dict[str, Any],
        status: str,
        items: list[dict[str, Any]],
    ) -> None:
        run_row = EvaluationRunRow(
            run_id=run_id,
            model_provider=model_provider,
            model_name=model_name,
            parameters=parameters,
            summary=summary,
            status=status,
            completed_at=datetime.now(UTC) if status in {"completed", "failed"} else None,
        )
        async with self._db.session() as session:
            session.add(run_row)
            await session.flush()
            for item in items:
                session.add(
                    EvaluationItemRow(
                        evaluation_run_id=run_row.id,
                        question_id=str(item.get("question_id", "")),
                        category=str(item.get("category", "")),
                        expected=item.get("expected", {}),
                        actual=item.get("actual", {}),
                        metrics=item.get("metrics", {}),
                    )
                )
            await session.commit()


class InMemoryAuditRepository:
    """Ephemeral test double used exclusively by unit tests (not a database)."""

    def __init__(self) -> None:
        self.questions: dict[str, dict[str, Any]] = {}
        self.provenance: dict[str, list[ProvenanceLogRecord]] = {}
        self.verdicts: dict[str, list[GuardrailVerdictRecord]] = {}
        self.responses: dict[str, dict[str, Any]] = {}
        self.eval_runs: dict[str, dict[str, Any]] = {}

    async def save_question(
        self, request_id: str, normalised_text: str, client_ip: str = ""
    ) -> None:
        redacted = redact_text(normalised_text)
        self.questions[request_id] = {
            "normalised_text": redacted,
            "raw_hash": _sha256_hex(redacted),
            "created_at": datetime.now(UTC),
        }

    async def save_provenance(
        self,
        request_id: str,
        server_url: str,
        tool_name: str,
        arguments: dict[str, Any],
        raw_request: dict[str, Any],
        raw_response: dict[str, Any],
        http_status: int | None,
        duration_ms: float,
        raw_hash: str,
        as_of: str | None = None,
    ) -> None:
        entry = ProvenanceLogRecord(
            id=str(uuid.uuid4()),
            server_url=server_url,
            tool_name=tool_name,
            arguments=redact_value(arguments),
            raw_request=redact_value(raw_request),
            raw_response=redact_value(raw_response),
            http_status=http_status,
            duration_ms=duration_ms,
            raw_hash=raw_hash,
            as_of=as_of,
            fetched_at=datetime.now(UTC),
        )
        self.provenance.setdefault(request_id, []).append(entry)

    async def save_guardrail_verdict(
        self, request_id: str, verdict: GuardrailVerdictRecord
    ) -> None:
        self.verdicts.setdefault(request_id, []).append(verdict)

    async def save_response(self, response: AskResponse) -> None:
        self.responses[response.request_id] = response.model_dump(mode="json")

    async def get_audit(self, request_id: str) -> AuditRecord | None:
        q = self.questions.get(request_id)
        if q is None:
            return None
        return AuditRecord(
            request_id=request_id,
            question_normalised=q["normalised_text"],
            question_hash=q["raw_hash"],
            created_at=q["created_at"],
            response=self.responses.get(request_id),
            provenance=self.provenance.get(request_id, []),
            guardrail_verdicts=self.verdicts.get(request_id, []),
        )

    async def save_eval_run(
        self,
        run_id: str,
        model_provider: str,
        model_name: str,
        parameters: dict[str, Any],
        summary: dict[str, Any],
        status: str,
        items: list[dict[str, Any]],
    ) -> None:
        self.eval_runs[run_id] = {
            "provider": model_provider,
            "model": model_name,
            "parameters": parameters,
            "summary": summary,
            "status": status,
            "items": items,
        }
