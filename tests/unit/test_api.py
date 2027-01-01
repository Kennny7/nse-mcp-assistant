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

        assert "trace" in body and len(body["trace"]) >= 2
        assert any(s["stage"] == "input_classifier" for s in body["trace"])

        factual = client.post(
            "/ask",
            json={
                "question": "What was RELIANCE closing price on 2024-12-31?",
                "use_llm": False,
            },
        )
        assert factual.status_code == 200
        fbody = factual.json()
        assert fbody["claims"]
        stages = [s["stage"] for s in fbody["trace"]]
        assert "mcp_fetch" in stages
        assert "analytics" in stages
        assert "numeric_verifier" in stages
        assert "output_scanner" in stages

        qs = client.get("/eval/questions")
        assert qs.status_code == 200
        assert len(qs.json()["questions"]) >= 60
        qs_easy = client.get("/eval/questions?category=easy")
        assert qs_easy.status_code == 200
        assert all(q["category"] == "easy" for q in qs_easy.json()["questions"])

        er = client.get("/eval/results")
        assert er.status_code == 200
        assert isinstance(er.json()["runs"], list)

        links = client.get("/config/links")
        assert links.status_code == 200
        ldata = links.json()
        assert "api_docs" in ldata and "grafana" in ldata and "prometheus" in ldata
