"""Opt-in LIVE_LLM M6 evaluation CLI runner strictly separated from offline results."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from app.config import Settings, get_settings
from eval.evaluator_core import EvalSuiteReport, run_evaluation_suite, write_eval_artifacts


async def run_live_llm_cli(
    *,
    limit: int | None = 10,
    settings: Settings | None = None,
    output_dir: Path | None = None,
) -> EvalSuiteReport:
    """Execute opt-in LIVE_LLM evaluation; refuses offline fallback cleanly."""
    resolved = settings or get_settings()
    if resolved.llm_provider == "offline" or not resolved.llm_api_key:
        raise RuntimeError(
            "LIVE_LLM evaluation requires LLM_PROVIDER in {'openai','gemini','anthropic'} "
            "and a valid LLM_API_KEY configured via environment variables."
        )

    backend_dir = Path(__file__).resolve().parents[1]
    intents_path = backend_dir.parent / "data" / "intents.json"
    reports_dir = output_dir or (Path(__file__).resolve().parent / "reports")

    report = await run_evaluation_suite(
        suite_mode="LIVE_LLM",
        settings=resolved,
        intents_path=intents_path,
        limit=limit,
    )
    write_eval_artifacts(
        report,
        json_path=reports_dir / "live_llm_report.json",
        md_path=reports_dir / "live_llm_summary.md",
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Twiggy Genie opt-in LIVE_LLM M6 suite.")
    parser.add_argument("--limit", type=int, default=10, help="Number of intents to evaluate.")
    args = parser.parse_args()

    report = asyncio.run(run_live_llm_cli(limit=args.limit))
    print(
        f"[{report.suite_mode}] provider={report.llm_provider} model={report.llm_model} "
        f"passed={report.passed_intents}/{report.total_intents} "
        f"violations={report.constraint_violations} "
        f"avg_tool_calls={report.avg_tool_calls} "
        f"avg_latency_ms={report.avg_latency_ms} "
        f"cost_inr={report.cost_inr}"
    )


if __name__ == "__main__":
    main()
