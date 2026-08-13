"""CLI entry point for pr-verifier-agent."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pr_verifier.classifier import classify
from pr_verifier.config import load_config, default_config
from pr_verifier.github import fetch_pr_metadata, parse_pr_url
from pr_verifier.report import generate_report
from pr_verifier.runner import run_validation_plan


def _build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="pr-verifier",
        description="Verify GitHub PRs against baseline and generate reports.",
    )
    subparsers = parser.add_subparsers(dest="command")

    verify_parser = subparsers.add_parser(
        "verify",
        help="Verify a pull request",
    )
    verify_parser.add_argument(
        "pr_url",
        help="GitHub pull request URL (e.g. https://github.com/owner/repo/pull/123)",
    )
    verify_parser.add_argument(
        "--config",
        "-c",
        help="Path to TOML configuration file",
        default=None,
    )
    verify_parser.add_argument(
        "--output",
        "-o",
        help="Output report file path (default: stdout)",
        default=None,
    )

    return parser


def _run_verify(args: argparse.Namespace) -> int:
    """Execute the verify command."""
    pr_url = args.pr_url
    config_path = args.config
    output_path = args.output

    # Validate URL early
    try:
        parse_pr_url(pr_url)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    # Load config
    if config_path:
        try:
            config = load_config(config_path)
        except FileNotFoundError:
            print(f"Error: Config file not found: {config_path}", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error: Failed to load config: {e}", file=sys.stderr)
            return 1
    else:
        config = default_config()

    # Fetch PR metadata
    try:
        pr = fetch_pr_metadata(pr_url)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    # Run validation plan
    commands = config.commands
    if commands:
        base_summary, candidate_summary = run_validation_plan(
            commands,
            base_cwd=None,  # MVP: no worktree support yet
            candidate_cwd=None,
        )
    else:
        base_summary = None
        candidate_summary = None

    # Classify
    classification = classify(base_summary, candidate_summary)

    # Generate report
    commands_planned = [cmd.command for cmd in commands] if commands else None
    report = generate_report(
        pr=pr,
        classification=classification,
        base_summary=base_summary,
        candidate_summary=candidate_summary,
        commands_planned=commands_planned,
    )

    # Output
    if output_path:
        output_file = Path(output_path)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_text(report, encoding="utf-8")
        print(f"Report written to {output_path}")
    else:
        print(report)

    return 0


def main(argv: list[str] | None = None) -> int:
    """Main entry point."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "verify":
        return _run_verify(args)

    print(f"Unknown command: {args.command}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
