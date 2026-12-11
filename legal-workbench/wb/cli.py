"""python -m wb.cli tasks.json -o answers.json

Owner: Developer A.

--mode real (default): LLMExecutor + LLMJudge; needs LLM_BASE_URL and LLM_API_KEY (.env).
--mode mock: StubExecutor (one search, no LLM) + a ScriptedJudge that approves; for smoke tests only.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from wb.config import load_config
from wb.llm import LLMUnavailable
from wb.runner import mock_deps, real_deps, run_all
from wb.trace import new_run_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m wb.cli", description="Team 1 legal workbench")
    parser.add_argument("tasks", help="path to tasks.json")
    parser.add_argument("-o", "--output", default="answers.json", help="where to write answers.json")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every task")
    parser.add_argument("--trace-dir", help="where to write trace.jsonl (default: runs/<timestamp>)")
    parser.add_argument("--resume", action="store_true",
                        help="reuse finished tasks from <output>.checkpoint.jsonl after an interrupted run")
    parser.add_argument("--mode", choices=["real", "mock"], default="real", help="real models, or offline mock")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    if args.mode == "mock":
        print("mode: mock (StubExecutor + approving ScriptedJudge) - not for the competition", file=sys.stderr)
        deps = mock_deps(cfg)
    else:
        try:
            deps = real_deps(cfg)
        except LLMUnavailable as exc:
            print(f"cannot start in real mode: {exc}", file=sys.stderr)
            return 2
        print(f"mode: real (executor {cfg['llm']['executor_model']}, judge {cfg['llm']['judge_model']})",
              file=sys.stderr)

    trace_dir = new_run_dir(args.trace_dir)
    report = asyncio.run(run_all(args.tasks, args.output, deps=deps, cfg=cfg, trace_dir=trace_dir,
                                 resume=args.resume))
    summary = ", ".join(f"{k}={v}" for k, v in sorted(report.outcomes.items()))
    print(f"{len(report.answers)} answers written to {args.output} ({summary}) in {report.elapsed_s}s"
          + (f", {report.reused} reused from the checkpoint" if report.reused else ""), file=sys.stderr)
    for problem in report.problems:
        print(f"PROBLEM {problem}", file=sys.stderr)
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
