"""Classification logic for PR verification results."""

from __future__ import annotations

from enum import Enum

from pr_verifier.runner import RunSummary, CommandStatus


class Classification(str, Enum):
    """Classification of a PR's verification result."""

    PASSED = "passed"
    CANDIDATE_FAILED = "candidate_failed"
    BASELINE_FAILED = "baseline_failed"
    BOTH_FAILED = "both_failed"
    NOT_RUN = "not_run"


def classify(
    base_summary: RunSummary | None,
    candidate_summary: RunSummary | None,
) -> Classification:
    """Classify the PR based on base and candidate results.

    Classification rules:
    - NOT_RUN: no commands were executed (all skipped or summaries are None)
    - PASSED: candidate passed (regardless of base)
    - CANDIDATE_FAILED: candidate failed and base passed
    - BASELINE_FAILED: base failed and candidate passed
    - BOTH_FAILED: both base and candidate failed

    Note: BASELINE_FAILED means the failure exists on the base branch too,
    so the PR is unlikely to be the cause. This is the key insight this
    tool provides.
    """
    if candidate_summary is None or base_summary is None:
        return Classification.NOT_RUN

    # Check if all results are skipped (no real execution happened)
    candidate_has_real = any(
        r.status != CommandStatus.SKIPPED for r in candidate_summary.results
    )
    base_has_real = any(
        r.status != CommandStatus.SKIPPED for r in base_summary.results
    )

    if not candidate_has_real and not base_has_real:
        return Classification.NOT_RUN

    candidate_passed = candidate_summary.all_passed
    base_passed = base_summary.all_passed

    if candidate_passed:
        if base_passed:
            return Classification.PASSED
        else:
            return Classification.BASELINE_FAILED
    else:
        if base_passed:
            return Classification.CANDIDATE_FAILED
        else:
            return Classification.BOTH_FAILED
