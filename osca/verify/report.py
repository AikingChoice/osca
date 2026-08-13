"""Markdown report generation for verification results."""

from __future__ import annotations

import os
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from osca.models import (
    CommandClassification,
    CommandSummary,
    OverallClassification,
    VerificationRecord,
)


_CLASSIFICATION_LABELS = {
    OverallClassification.PASSED: "Passed",
    OverallClassification.CANDIDATE_FAILED: "Candidate Failed",
    OverallClassification.BASELINE_FAILED: "Baseline Failed",
    OverallClassification.INCONCLUSIVE: "Inconclusive",
    OverallClassification.NOT_RUN: "Not Run",
}

_CMD_CLASSIFICATION_LABELS = {
    CommandClassification.PASSED: "passed",
    CommandClassification.CANDIDATE_FAILED: "candidate_failed",
    CommandClassification.BASELINE_FAILED: "baseline_failed",
    CommandClassification.BOTH_FAILED_SAME: "both_failed_same",
    CommandClassification.BOTH_FAILED_DIFFERENT: "both_failed_different",
    CommandClassification.NOT_RUN: "not_run",
}

_INTERPRETATIONS = {
    OverallClassification.PASSED: (
        "All configured checks passed on the candidate. "
        "No candidate-only regressions were observed."
    ),
    OverallClassification.CANDIDATE_FAILED: (
        "One or more configured checks failed on the candidate but passed on "
        "the baseline. These are candidate-only regressions."
    ),
    OverallClassification.BASELINE_FAILED: (
        "Failures were observed, but all candidate failures also exist on the "
        "baseline. No candidate-only regression was observed in configured checks. "
        "This is NOT proof of correctness."
    ),
    OverallClassification.INCONCLUSIVE: (
        "Both candidate and baseline failed, but with different signatures. "
        "Manual investigation is required."
    ),
    OverallClassification.NOT_RUN: (
        "No verification commands were executed."
    ),
}


def generate_report(record: VerificationRecord) -> str:
    """Generate a Markdown verification report.

    Does not embed full logs; references log paths instead.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    sections: list[str] = []

    # Header
    sections.append("# OSCA Verification Report\n")
    sections.append(f"**Generated:** {now}\n")

    # Target metadata
    sections.append("## Target\n")
    sections.append(f"| Field | Value |")
    sections.append(f"|-------|-------|")
    if record.target_repository:
        sections.append(f"| Repository | `{record.target_repository}` |")
    if record.target_number is not None:
        sections.append(f"| Target | `#{record.target_number}` {record.target_title} |")
    if record.target_url:
        sections.append(f"| URL | {record.target_url} |")
    sections.append(f"| Candidate HEAD | `{record.candidate_head[:12]}` |")
    sections.append(f"| Base ref | `{record.base_ref}` |")
    sections.append(f"| Base commit | `{record.base_commit[:12]}` |")
    sections.append(f"| Merge-base | `{record.merge_base[:12]}` |")
    sections.append(f"| Dirty working tree | {'yes' if record.dirty else 'no'} |")
    sections.append(f"| Config | `{record.config_path}` |")
    sections.append("")

    if record.dirty:
        sections.append(
            "> **Note:** Candidate checks include local (uncommitted) changes.\n"
        )

    # Commands
    sections.append("## Commands\n")
    sections.append("| # | Command | Classification | Candidate | Baseline |")
    sections.append("|---|---------|---------------|-----------|----------|")

    for i, cmd in enumerate(record.commands, 1):
        argv_str = json.dumps(cmd.argv, ensure_ascii=False).replace("|", "\\|")
        class_label = _CMD_CLASSIFICATION_LABELS.get(
            cmd.classification, cmd.classification.value
        )

        # Candidate status
        cand_info = f"{cmd.candidate_status}, {cmd.candidate_duration:.1f}s"
        if cmd.candidate_exit_code is not None:
            cand_info += f", exit={cmd.candidate_exit_code}"

        # Baseline status
        base_info = f"{cmd.baseline_status}, {cmd.baseline_duration:.1f}s"
        if cmd.baseline_exit_code is not None:
            base_info += f", exit={cmd.baseline_exit_code}"

        sections.append(
            f"| {i} | `{argv_str}` | {class_label} | {cand_info} | {base_info} |"
        )

    sections.append("")

    # Log paths
    sections.append("## Logs\n")
    for cmd in record.commands:
        if cmd.candidate_log_path or cmd.baseline_log_path:
            sections.append(f"### {cmd.name}\n")
            if cmd.candidate_log_path:
                link = os.path.relpath(
                    cmd.candidate_log_path, Path(record.report_path).parent
                ).replace("\\", "/").replace(" ", "%20")
                sections.append(f"- Candidate: [{cmd.candidate_log_path}]({link})")
            if cmd.baseline_log_path:
                link = os.path.relpath(
                    cmd.baseline_log_path, Path(record.report_path).parent
                ).replace("\\", "/").replace(" ", "%20")
                sections.append(f"- Baseline: [{cmd.baseline_log_path}]({link})")
            sections.append("")

    # Overall classification
    sections.append("## Overall Classification\n")
    label = _CLASSIFICATION_LABELS.get(
        record.overall, record.overall.value
    )
    sections.append(f"**{label}**\n")

    interpretation = _INTERPRETATIONS.get(record.overall, "")
    if interpretation:
        sections.append(f"{interpretation}\n")

    return "\n".join(sections)


def write_report_atomic(content: str, path: str | Path) -> None:
    """Write report content atomically to the given path.

    Uses temp-file-rename strategy.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(
        suffix=".tmp",
        prefix=".report_",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_path, str(path))
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
