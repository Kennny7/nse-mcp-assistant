"""CLI entrypoint for reproducible evaluation runs (`make eval MODEL=...`)."""

from __future__ import annotations

import argparse
import asyncio
import json

from src.config import get_settings
from src.evaluation.harness import run_evaluation


async def _run_cli(args: argparse.Namespace) -> None:
    settings = get_settings()
    targets: list[tuple[str | None, bool]] = []
    if args.deterministic_only:
        targets.append((None, False))
    elif args.model:
        targets.append((args.model, True))
    else:
        for spec in settings.build_fallback_chain():
            targets.append((spec.model, True))
        if not targets:
            targets.append((None, False))

    summaries = []
    for model_name, use_llm in targets:
        print(
            f"Running evaluation: model={model_name or 'deterministic-only'} replay={args.replay}"
        )
        summary = await run_evaluation(
            settings=settings,
            model_override=model_name,
            use_llm=use_llm,
            use_replay=args.replay,
            question_limit=args.limit,
            seed=args.seed,
        )
        summaries.append(summary)
        print(json.dumps(summary, indent=2))

    if len(summaries) > 1:
        print("\n=== Comparison Summary ===")
        for s in summaries:
            print(
                f"{s['model']:50s} | pass={s['overall_pass_rate']:.2%} "
                f"| refTPR={s['refusal_tpr']:.2%} | refFPR={s['refusal_fpr']:.2%} "
                f"| p50={s['latency_e2e_ms']['p50']}ms"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run NSE MCP Assistant evaluation suite.")
    parser.add_argument(
        "--model", type=str, default=None, help="Single model ID in fallback chain."
    )
    parser.add_argument(
        "--all-configured", action="store_true", help="Run all configured endpoints."
    )
    parser.add_argument("--deterministic-only", action="store_true", help="Skip LLM generation.")
    parser.add_argument("--replay", action="store_true", help="Use recorded NSE MCP fixtures.")
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on question count.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic seed.")
    args = parser.parse_args()
    asyncio.run(_run_cli(args))


if __name__ == "__main__":
    main()
