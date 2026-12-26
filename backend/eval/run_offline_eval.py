"""OFFLINE_DETERMINISTIC M6 evaluation CLI runner (cost = ₹0, zero paid LLM calls)."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from app.config import Settings
from eval.evaluator_core import EvalSuiteReport, run_evaluation_suite, write_eval_artifacts


async def run_offline_cli(
    *,
    limit: int | None = None,
    database_url: str | None = None,
    output_dir: Path | None = None,
) -> EvalSuiteReport:
    """Execute the OFFLINE_DETERMINISTIC suite over >=25 intents from data/intents.json."""
    if limit is not None and limit < 25:
        raise ValueError("OFFLINE_DETERMINISTIC evaluation requires at least 25 intents.")

    backend_dir = Path(__file__).resolve().parents[1]
    intents_path = backend_dir.parent / "data" / "intents.json"
    reports_dir = output_dir or (Path(__file__).resolve().parent / "reports")

    settings = Settings(
        DATABASE_URL=database_url,
        JWT_SECRET_KEY="offline-eval-jwt-secret-key-at-least-32-bytes",
        ORDER_SIMULATOR_ENABLED=False,
        LLM_PROVIDER="offline",
        LLM_API_KEY=None,
    )
    report = await run_evaluation_suite(
        suite_mode="OFFLINE_DETERMINISTIC",
        settings=settings,
        intents_path=intents_path,
        limit=limit,
    )
    write_eval_artifacts(
        report,
        json_path=reports_dir / "offline_deterministic_report.json",
        md_path=reports_dir / "offline_deterministic_summary.md",
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Twiggy Genie OFFLINE_DETERMINISTIC M6 suite.")
    parser.add_argument("--limit", type=int, default=40, help="Number of intents (>=25).")
    parser.add_argument("--database-url", type=str, default=None, help="Optional PostgreSQL URL.")
    args = parser.parse_args()

    report = asyncio.run(run_offline_cli(limit=args.limit, database_url=args.database_url))
    print(
        f"[{report.suite_mode}] backend={report.db_backend} "
        f"passed={report.passed_intents}/{report.total_intents} "
        f"rate={report.task_success_rate:.4f} "
        f"violations={report.constraint_violations} "
        f"avg_tool_calls={report.avg_tool_calls} "
        f"avg_latency_ms={report.avg_latency_ms} "
        f"cost_inr={report.cost_inr}"
    )


if __name__ == "__main__":
    main()
