"""Classification logic for verification results.

Per-command classification and overall classification with precedence:
    candidate_failed > inconclusive > baseline_failed > passed > not_run
"""

from __future__ import annotations

import hashlib
import re

from osca.models import CommandClassification, OverallClassification
from osca.verify.runner import CommandResult, CommandStatus


def _normalize_output(text: str, repo_path: str = "") -> str:
    """Normalize output for fingerprinting.

    - Normalize line endings to \\n
    - Replace absolute paths containing the repo_path
    - Strip surrounding whitespace
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if repo_path:
        # Replace absolute paths that include the repo path.
        path_variants = {
            repo_path,
            repo_path.replace("\\", "/"),
            repo_path.replace("/", "\\"),
        }
        for path in sorted(path_variants, key=len, reverse=True):
            if path:
                normalized = re.sub(
                    re.escape(path), "<REPO>", normalized, flags=re.IGNORECASE
                )
    return normalized.strip()


def failure_fingerprint(
    result: CommandResult,
    repo_path: str = "",
) -> str:
    """Compute a deterministic SHA-256 fingerprint of a failed command's output.

    Normalizes line endings and absolute paths before hashing.
    Returns a hex digest string.
    """
    combined = _normalize_output(
        result.stdout + "\n" + result.stderr,
        repo_path=repo_path,
    )
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


def classify_command(
    candidate: CommandResult,
    baseline: CommandResult,
    candidate_repo_path: str = "",
    baseline_repo_path: str = "",
) -> CommandClassification:
    """Classify a single command based on candidate and baseline results.

    Classification:
    - passed: both pass
    - candidate_failed: candidate fails/times out, baseline passes
    - baseline_failed: candidate passes, baseline fails/times out
    - both_failed_same: both fail with same status, exit code, and fingerprint
    - both_failed_different: both fail but signatures differ
    """
    cand_pass = candidate.status == CommandStatus.PASSED
    base_pass = baseline.status == CommandStatus.PASSED

    if cand_pass and base_pass:
        return CommandClassification.PASSED

    if cand_pass and not base_pass:
        return CommandClassification.BASELINE_FAILED

    if not cand_pass and base_pass:
        return CommandClassification.CANDIDATE_FAILED

    # Both failed. Check if they failed the same way.
    cand_fp = failure_fingerprint(candidate, candidate_repo_path)
    base_fp = failure_fingerprint(
        baseline, baseline_repo_path or candidate_repo_path
    )

    same_status = candidate.status == baseline.status
    same_exit = candidate.exit_code == baseline.exit_code
    same_fp = cand_fp == base_fp

    if same_status and same_exit and same_fp:
        return CommandClassification.BOTH_FAILED_SAME

    return CommandClassification.BOTH_FAILED_DIFFERENT


def classify_overall(
    command_classifications: list[CommandClassification],
) -> OverallClassification:
    """Compute overall classification from per-command results.

    Precedence (highest wins):
    candidate_failed > inconclusive > baseline_failed > passed > not_run
    """
    if not command_classifications:
        return OverallClassification.NOT_RUN

    # Check if all are not_run.
    if all(c == CommandClassification.NOT_RUN for c in command_classifications):
        return OverallClassification.NOT_RUN

    # Check for any candidate_failed.
    if any(c == CommandClassification.CANDIDATE_FAILED for c in command_classifications):
        return OverallClassification.CANDIDATE_FAILED

    # Check for any both_failed_different (inconclusive).
    if any(c == CommandClassification.BOTH_FAILED_DIFFERENT for c in command_classifications):
        return OverallClassification.INCONCLUSIVE

    # Check for any baseline_failed or both_failed_same.
    if any(
        c in (CommandClassification.BASELINE_FAILED, CommandClassification.BOTH_FAILED_SAME)
        for c in command_classifications
    ):
        return OverallClassification.BASELINE_FAILED

    # All passed.
    if all(c == CommandClassification.PASSED for c in command_classifications):
        return OverallClassification.PASSED

    # Fallback (shouldn't reach here with valid inputs).
    return OverallClassification.NOT_RUN
