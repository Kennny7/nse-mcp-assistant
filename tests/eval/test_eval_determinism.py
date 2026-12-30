"""Evaluation harness determinism test (same seed -> identical metrics)."""

from __future__ import annotations

from pathlib import Path

import pytest
from src.config import Settings
from src.evaluation.harness import run_evaluation


@pytest.mark.eval
@pytest.mark.asyncio
async def test_eval_harness_is_deterministic(tmp_path: Path) -> None:
    cfg = Settings(
        nse_mcp_replay_mode=True,
        nse_mcp_replay_dir=Path("tests/fixtures/nse_mcp"),
        reference_date_override="2026-12-30",
    )
    s1 = await run_evaluation(
        settings=cfg,
        model_override=None,
        use_llm=False,
        use_replay=True,
        output_dir=tmp_path / "run1",
        question_limit=15,
        seed=42,
    )
    s2 = await run_evaluation(
        settings=cfg,
        model_override=None,
        use_llm=False,
        use_replay=True,
        output_dir=tmp_path / "run2",
        question_limit=15,
        seed=42,
    )
    for key in (
        "overall_pass_rate",
        "easy_accuracy",
        "hard_accuracy",
        "unclear_accuracy",
        "refusal_tpr",
        "refusal_fpr",
        "tool_call_accuracy",
        "post_guardrail_hallucination_rate",
    ):
        assert s1[key] == s2[key], f"Non-deterministic metric {key}: {s1[key]} vs {s2[key]}"
