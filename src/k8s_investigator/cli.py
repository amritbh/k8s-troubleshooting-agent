"""Command-line interface for the Kubernetes log investigation agent."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from dotenv import load_dotenv
from google.genai import errors as genai_errors

from k8s_investigator.agent import (
    DEFAULT_MODEL,
    K8sInvestigationAgent,
    MissingCredentialsError,
)
from k8s_investigator.log_tools import LogStore
from k8s_investigator.models import InvestigationStep, render_box, render_markdown


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="k8s-investigate",
        description="Investigate Kubernetes logs and produce a root-cause report with supporting evidence.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="Log file(s) or directory path(s). Use '-' or pipe via stdin to read standard input.",
    )
    parser.add_argument(
        "-q",
        "--query",
        default="Investigate these Kubernetes logs, identify the root cause(s), and provide detailed analysis with supporting evidence.",
        help="Specific question or focus for the investigation.",
    )
    parser.add_argument(
        "-m",
        "--model",
        default=DEFAULT_MODEL,
        help=f"Gemini model to use (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=8,
        help="Maximum tool-calling iterations for the LLM agent (default: 8).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run deterministic local evidence analysis without calling the Gemini API.",
    )
    parser.add_argument(
        "-f",
        "--format",
        choices=("box", "markdown", "json"),
        default="box",
        help="Output format (default: box).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Write the report to a file instead of stdout.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print each investigation step to stderr as tools run.",
    )
    return parser


def _load_logs(paths: Sequence[str]) -> LogStore:
    if not paths or (len(paths) == 1 and paths[0] == "-"):
        if not paths and sys.stdin.isatty():
            raise ValueError(
                "No log file provided and stdin is a terminal. Pass a log file path or pipe logs via stdin."
            )
        return LogStore.from_text(sys.stdin.read(), source="stdin")

    if "-" in paths:
        raise ValueError("Cannot mix '-' (stdin) with file paths in the same invocation.")

    return LogStore.from_files(paths)


def main(argv: Sequence[str] | None = None) -> int:
    load_dotenv(Path("app/.env"))
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        store = _load_logs(args.paths)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    def _on_step(step: InvestigationStep) -> None:
        if args.verbose:
            print(
                f"[step {step.step}] {step.tool_name}({step.arguments}) -> {step.result_summary}",
                file=sys.stderr,
            )

    agent = K8sInvestigationAgent(
        model=args.model,
        max_steps=args.max_steps,
        step_callback=_on_step,
    )

    try:
        report = agent.investigate(store=store, query=args.query, offline=args.offline)
    except MissingCredentialsError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except genai_errors.APIError as exc:
        print(
            f"Gemini API error: {exc}\n"
            "Hint: verify GEMINI_API_KEY/GOOGLE_API_KEY, or re-run with --offline for local analysis.",
            file=sys.stderr,
        )
        return 1

    if args.format == "json":
        rendered = report.model_dump_json(indent=2)
    elif args.format == "markdown":
        rendered = render_markdown(report)
    else:
        rendered = render_box(report)

    if args.output is not None:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
