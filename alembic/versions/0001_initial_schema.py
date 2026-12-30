"""Initial PostgreSQL schema for questions, provenance, responses, verdicts, and eval runs.

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-30 10:30:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "questions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("request_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("raw_hash", sa.String(length=80), nullable=False),
        sa.Column("normalised_text", sa.Text(), nullable=False),
        sa.Column("client_ip_hash", sa.String(length=80), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_questions_request_id", "questions", ["request_id"])

    op.create_table(
        "provenance",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("server_url", sa.String(length=255), nullable=False),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("arguments", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("raw_request", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("raw_response", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("raw_hash", sa.String(length=80), nullable=False),
        sa.Column("as_of", sa.String(length=64), nullable=True),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_provenance_request_id", "provenance", ["request_id"])
    op.create_index("ix_provenance_tool_name", "provenance", ["tool_name"])
    op.create_index("ix_provenance_raw_hash", "provenance", ["raw_hash"])

    op.create_table(
        "responses",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("request_id", sa.String(length=64), nullable=False, unique=True),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("claims", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("refusals", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("symbol_status", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("confidence", sa.String(length=16), nullable=False, server_default="none"),
        sa.Column("model_provider", sa.String(length=64), nullable=True),
        sa.Column("model_name", sa.String(length=200), nullable=True),
        sa.Column("trust_tier", sa.String(length=32), nullable=True),
        sa.Column("fallback_used", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("data_mode", sa.String(length=32), nullable=False, server_default="none"),
        sa.Column("latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("llm_latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_responses_request_id", "responses", ["request_id"])

    op.create_table(
        "guardrail_verdicts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("control_name", sa.String(length=128), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_guardrail_verdicts_request_id", "guardrail_verdicts", ["request_id"])

    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("run_id", sa.String(length=80), nullable=False, unique=True),
        sa.Column("model_provider", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=200), nullable=False),
        sa.Column("parameters", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("summary", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="running"),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_evaluation_runs_run_id", "evaluation_runs", ["run_id"])

    op.create_table(
        "evaluation_items",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "evaluation_run_id",
            sa.String(length=36),
            sa.ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("question_id", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("expected", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("actual", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("metrics", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_evaluation_items_evaluation_run_id", "evaluation_items", ["evaluation_run_id"]
    )
    op.create_index("ix_evaluation_items_question_id", "evaluation_items", ["question_id"])


def downgrade() -> None:
    op.drop_table("evaluation_items")
    op.drop_table("evaluation_runs")
    op.drop_table("guardrail_verdicts")
    op.drop_table("responses")
    op.drop_table("provenance")
    op.drop_table("questions")
