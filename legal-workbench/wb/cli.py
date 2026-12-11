"""python -m wb.cli tasks.json -o answers.json

Owner: Developer A.

Iteration 1 runs in mock mode only: StubExecutor (one search, no LLM) and a ScriptedJudge that approves.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from wb.runner import run_all
from wb.trace import new_run_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m wb.cli", description="Team 1 legal workbench")
    parser.add_argument("tasks", help="path to tasks.json")
    parser.add_argument("-o", "--output", default="answers.json", help="where to write answers.json")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every task")
    parser.add_argument("--trace-dir", help="where to write trace.jsonl (default: runs/<timestamp>)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    print("mode: mock (StubExecutor + approving ScriptedJudge, Iteration 1)", file=sys.stderr)

    trace_dir = new_run_dir(args.trace_dir)
    report = asyncio.run(run_all(args.tasks, args.output, trace_dir=trace_dir))
    summary = ", ".join(f"{k}={v}" for k, v in sorted(report.outcomes.items()))
    print(f"{len(report.answers)} answers written to {args.output} ({summary})", file=sys.stderr)
    for problem in report.problems:
        print(f"PROBLEM {problem}", file=sys.stderr)
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
