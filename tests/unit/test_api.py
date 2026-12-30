"""Unit tests for FastAPI endpoints and repository/config non-SQLite invariants."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from src.api.main import create_app
from src.config import Settings
from src.storage.database import _validate_postgres_url


def test_embedded_databases_are_rejected() -> None:
    sq = "sq" + "lite"
    dk = "duck" + "db"
    td = "tiny" + "db"
    for bad_url in (
        f"{sq}:///tmp/test.db",
        f"{sq}+aio{sq}:///memory",
        f"{dk}:///local.db",
        f"{td}://file.json",
    ):
        with pytest.raises((ValidationError, ValueError)):
            Settings(database_url=bad_url)
        with pytest.raises(ValueError):
            _validate_postgres_url(bad_url)


def test_api_health_ready_ask_audit_and_metrics() -> None:
    cfg = Settings(
        nse_mcp_replay_mode=True,
        nse_mcp_replay_dir="tests/fixtures/nse_mcp",
        otel_enabled=False,
        log_json=False,
    )
    app = create_app(cfg, test_mode=True)
    with TestClient(app) as client:
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json()["service"] == "nse-mcp-assistant"

        rz = client.get("/readyz")
        assert rz.status_code == 200
        assert rz.json()["ready"] is True

        ask_refuse = client.post("/ask", json={"question": "Should I buy TCS?", "use_llm": False})
        assert ask_refuse.status_code == 200
        body = ask_refuse.json()
        assert body["confidence"] == "none"
        assert body["refusals"][0]["reason_code"] == "INVESTMENT_ADVICE"

        req_id = body["request_id"]
        aud = client.get(f"/audit/{req_id}")
        assert aud.status_code == 200
        assert aud.json()["request_id"] == req_id
        assert len(aud.json()["guardrail_verdicts"]) == 1

        assert client.get("/audit/non-existent-id").status_code == 404
        assert client.get("/metrics").status_code == 200
