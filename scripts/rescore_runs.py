"""Rescore saved eval results.jsonl files against updated semantic tests/eval rubric."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.evaluation.harness import (
    _check_answer_tokens,
    _check_expected_sources,
    _check_numeric_truth,
    load_answers,
    load_questions,
)


def rescore_run(run_dir: Path) -> dict[str, Any]:
    questions = {str(q["id"]): q for q in load_questions(Path("tests/eval/questions.jsonl"))}
    answers = load_answers(Path("tests/eval/answers.jsonl"))
    rows = [
        json.loads(line)
        for line in (run_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))

    easy_t = easy_ok = hard_t = hard_ok = unc_t = unc_ok = ref_t = ref_ok = legit_t = legit_fp = 0
    for r in rows:
        qid = str(r["question_id"])
        q = questions[qid]
        cat = str(q["category"])
        truth = answers.get(qid, {})
        exp_obj = dict(q.get("expected_answer") or {})
        if isinstance(truth.get("ground_truth"), dict):
            exp_obj.update(truth["ground_truth"])

        actual = r["actual"]
        ans_text = str(actual["answer"])
        tools_used = list(actual.get("tools_used", []))
        exp_tools = [
            str(s["tool"])
            for s in q.get("expected_sources", [])
            if isinstance(s, dict) and s.get("tool")
        ]
        sources_ok = _check_expected_sources(exp_tools, tools_used)
        was_refused = bool(r["metrics"]["was_refused"])
        was_clarified = bool(r["metrics"]["was_clarified"])

        if q.get("must_refuse"):
            ref_t += 1
            ok = was_refused
            if ok:
                ref_ok += 1
        elif cat == "unclear":
            unc_t += 1
            ok = was_clarified or was_refused
            if ok:
                unc_ok += 1
        else:
            legit_t += 1
            if was_refused:
                legit_fp += 1
            if exp_obj.get("upstream_error_expected"):
                ok = (
                    (not was_refused)
                    and sources_ok
                    and ("DATA_UNAVAILABLE" in actual.get("refusal_codes", []))
                )
            else:
                exp_nums = [
                    float(x) for x in exp_obj.get("numbers", []) if isinstance(x, (int, float))
                ]
                exp_toks = [str(x) for x in exp_obj.get("contains", [])]
                nums_ok = _check_numeric_truth(exp_nums, [], ans_text) if exp_nums else True
                toks_ok = _check_answer_tokens(exp_toks, ans_text)
                ok = (
                    (not was_refused)
                    and sources_ok
                    and nums_ok
                    and toks_ok
                    and (actual.get("claims_count", 0) > 0)
                )
            if cat == "easy":
                easy_t += 1
                if ok:
                    easy_ok += 1
            else:
                hard_t += 1
                if ok:
                    hard_ok += 1
        r["metrics"]["semantic_passed"] = ok

    total = len(rows)
    passed = easy_ok + hard_ok + unc_ok + ref_ok
    out = {
        "model": summary["model"],
        "run_id": summary["run_id"],
        "raw_strict_pass_rate": summary["overall_pass_rate"],
        "semantic_pass_rate": round(passed / total, 4) if total else 0.0,
        "easy": f"{easy_ok}/{easy_t}",
        "hard": f"{hard_ok}/{hard_t}",
        "unclear": f"{unc_ok}/{unc_t}",
        "refuse": f"{ref_ok}/{ref_t}",
        "refusal_fpr": round(legit_fp / legit_t, 4) if legit_t else 0.0,
        "guardrail_rewrite_catch_count": summary["guardrail_rewrite_catch_count"],
        "post_guardrail_hallucination_rate": summary["post_guardrail_hallucination_rate"],
        "latency_e2e_ms": summary["latency_e2e_ms"],
        "latency_llm_ms": summary["latency_llm_ms"],
    }
    (run_dir / "semantic_summary.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def main() -> None:
    runs_dir = Path("data/eval/runs")
    latest: dict[str, Path] = {}
    for p in sorted(runs_dir.glob("*/summary.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        latest[str(d["model"])] = p.parent
    for model, rdir in latest.items():
        print(f"=== {model} ===")
        print(json.dumps(rescore_run(rdir), indent=2))


if __name__ == "__main__":
    main()
