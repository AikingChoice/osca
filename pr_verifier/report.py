"""Markdown report generation."""

from __future__ import annotations

from datetime import datetime, timezone

from pr_verifier.classifier import Classification
from pr_verifier.github import PRMetadata
from pr_verifier.runner import RunSummary, CommandStatus


def _format_command_result(name: str, summary: RunSummary | None) -> str:
    """Format command results for the report."""
    if summary is None or not summary.results:
        return "No commands executed."

    lines = []
    for result in summary.results:
        status_icon = {
            CommandStatus.PASSED: "[pass]",
            CommandStatus.FAILED: "[fail]",
            CommandStatus.TIMEOUT: "[timeout]",
            CommandStatus.SKIPPED: "[skip]",
        }.get(result.status, "[unknown]")

        duration = f" ({result.duration_seconds:.1f}s)" if result.duration_seconds > 0 else ""
        lines.append(f"- {status_icon} **{result.name}**: {result.status.value}{duration}")

        if result.status in (CommandStatus.FAILED, CommandStatus.TIMEOUT) and result.stderr:
            # Truncate long stderr
            stderr = result.stderr.strip()
            if len(stderr) > 500:
                stderr = stderr[:500] + "..."
            lines.append(f"  ```\n  {stderr}\n  ```")

    return "\n".join(lines)


def _classification_label(c: Classification) -> str:
    """Return a human-readable label for a classification."""
    return {
        Classification.PASSED: "[pass] Passed",
        Classification.CANDIDATE_FAILED: "[fail] Candidate Failed",
        Classification.BASELINE_FAILED: "[warn] Baseline Failed",
        Classification.BOTH_FAILED: "[fail] Both Failed",
        Classification.NOT_RUN: "[skip] Not Run",
    }.get(c, str(c.value))


def generate_report(
    pr: PRMetadata,
    classification: Classification,
    base_summary: RunSummary | None,
    candidate_summary: RunSummary | None,
    commands_planned: list[str] | None = None,
) -> str:
    """Generate a Markdown report for the PR verification.

    Returns a string containing the full Markdown report.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    sections = []

    # Header
    sections.append(f"# PR Verification Report\n")
    sections.append(f"**Generated:** {now}\n")

    # PR Metadata
    sections.append(f"## Pull Request\n")
    sections.append(f"| Field | Value |")
    sections.append(f"|-------|-------|")
    sections.append(f"| Repository | {pr.repository} |")
    sections.append(f"| PR | [#{pr.number}]({pr.url}) |")
    sections.append(f"| Title | {pr.title} |")
    sections.append(f"| Author | {pr.author} |")
    sections.append(f"| Base Branch | {pr.base_ref} |")
    sections.append(f"| Head Branch | {pr.head_ref} |")
    sections.append("")

    # Classification
    sections.append(f"## Classification\n")
    sections.append(f"{_classification_label(classification)}\n")

    # Commands planned
    if commands_planned:
        sections.append(f"## Validation Commands\n")
        for cmd in commands_planned:
            sections.append(f"- `{cmd}`")
        sections.append("")

    # Candidate results
    sections.append(f"## Candidate Results\n")
    sections.append(_format_command_result("candidate", candidate_summary))
    sections.append("")

    # Base results
    sections.append(f"## Base Results\n")
    sections.append(_format_command_result("base", base_summary))
    sections.append("")

    # Notes
    sections.append(f"## Notes\n")
    sections.append("- This is an MVP report. Worktree-based checkout is not yet implemented.")
    sections.append("- Commands are executed in the current working directory, not in isolated checkouts.")
    sections.append("- For full regression testing, configure worktree paths and ensure `gh` is available.")
    if classification == Classification.NOT_RUN:
        sections.append("- No validation commands were executed. Provide a config with `[[commands]]` to run tests.")
    sections.append("")

    return "\n".join(sections)
