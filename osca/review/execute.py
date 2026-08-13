"""Orchestrator for the review-sync command.

Reads the PR already stored in OSCA state, queries GitHub through the
local gh CLI, stores a structured snapshot, and atomically writes a
concise local Markdown worklist.  Never mutates GitHub or the repository.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from osca.models import OSCAState, TargetType
from osca.review.gh import (
    GhError,
    check_gh_available,
    fetch_pr_checks,
    fetch_pr_view,
    fetch_review_threads,
)
from osca.review.models import LastReviewSync, ReviewSnapshot
from osca.review.report import (
    _collect_check_counts,
    _collect_thread_counts,
    generate_report,
    write_report_atomically,
)
from osca.state import load_state, save_state


class ReviewSyncError(Exception):
    """Raised when review-sync encounters a non-recoverable error."""


def _validate_pr_target(state: OSCAState) -> None:
    """Ensure the workspace targets a PR, not an issue."""
    if state.target_type != TargetType.PR:
        raise ReviewSyncError(
            f"review-sync requires a pull request target, "
            f"but this workspace targets an issue "
            f"(#{state.target.number}). "
            f"Only PR workspaces can be review-synced."
        )


def _build_snapshot(
    state: OSCAState,
    pr_data: dict,
    checks: list,
    threads: list,
    timestamp: str,
    report_path: str,
) -> ReviewSnapshot:
    """Build a ReviewSnapshot from gh query results."""
    author_data = pr_data.get("author") or {}
    author = author_data.get("login", "unknown") if isinstance(author_data, dict) else str(author_data)

    return ReviewSnapshot(
        timestamp=timestamp,
        number=pr_data.get("number", state.target.number),
        title=pr_data.get("title", state.target.title),
        url=pr_data.get("url", state.target.url),
        state=pr_data.get("state", ""),
        is_draft=pr_data.get("isDraft", False),
        review_decision=pr_data.get("reviewDecision") or "",
        merge_state_status=pr_data.get("mergeStateStatus") or "",
        base_ref_name=pr_data.get("baseRefName", ""),
        head_ref_name=pr_data.get("headRefName", ""),
        head_ref_oid=pr_data.get("headRefOid", ""),
        author=author,
        updated_at=pr_data.get("updatedAt", ""),
        checks=checks,
        threads=threads,
        report_path=report_path,
    )


def _build_last_review_sync(snapshot: ReviewSnapshot) -> LastReviewSync:
    """Build a compact LastReviewSync from a full snapshot."""
    check_counts = _collect_check_counts(snapshot.checks)
    thread_counts = _collect_thread_counts(snapshot.threads)

    return LastReviewSync(
        timestamp=snapshot.timestamp,
        review_decision=snapshot.review_decision,
        report_path=snapshot.report_path,
        checks_pass=check_counts["pass"],
        checks_fail=check_counts["fail"],
        checks_pending=check_counts["pending"],
        checks_skipping=check_counts["skipping"],
        checks_cancel=check_counts["cancel"],
        checks_unknown=check_counts["unknown"],
        threads_actionable=thread_counts["actionable"],
        threads_outdated=thread_counts["outdated"],
        threads_resolved=thread_counts["resolved"],
        checks=snapshot.checks,
        threads=snapshot.threads,
    )


def _extract_owner_repo(repository: str) -> tuple[str, str]:
    """Extract owner and repo from a 'owner/repo' string."""
    parts = repository.split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ReviewSyncError(f"Invalid repository format: {repository!r}")
    return parts[0], parts[1]


def review_sync(
    workspace: str | Path,
    output_path: Optional[str | Path] = None,
) -> tuple[ReviewSnapshot, LastReviewSync]:
    """Execute a review-sync: query GitHub and produce a report.

    Returns (snapshot, last_review_sync) on success.
    Raises ReviewSyncError on setup/query/parse/write failures.
    Preserves prior snapshot and report on failure.
    """
    # Load existing state.
    try:
        state = load_state(workspace)
    except FileNotFoundError as e:
        raise ReviewSyncError(str(e)) from e
    except ValueError as e:
        raise ReviewSyncError(f"Invalid state: {e}") from e

    # Require PR target.
    _validate_pr_target(state)

    # Require gh installed and authenticated.
    if not check_gh_available():
        raise ReviewSyncError(
            "gh CLI is not installed or not authenticated. "
            "Install gh and run 'gh auth login' before using review-sync."
        )

    # Extract owner/repo from state (explicit, not inferred from cwd).
    repository = state.target.repository
    owner, repo = _extract_owner_repo(repository)
    number = state.target.number

    # Determine output path.
    if output_path is None:
        report_path = str((Path(state.workspace) / "review.md").resolve())
    else:
        report_path = str(Path(output_path).resolve())

    # Query GitHub: PR summary, checks, review threads.
    try:
        pr_data = fetch_pr_view(owner, repo, number)
    except GhError as e:
        raise ReviewSyncError(f"Failed to fetch PR summary: {e}") from e
    if pr_data.get("number") != number:
        raise ReviewSyncError(
            f"GitHub returned PR #{pr_data.get('number')} but workspace targets #{number}"
        )

    try:
        checks = fetch_pr_checks(owner, repo, number)
    except GhError as e:
        raise ReviewSyncError(f"Failed to fetch checks: {e}") from e

    try:
        threads = fetch_review_threads(owner, repo, number)
    except GhError as e:
        raise ReviewSyncError(f"Failed to fetch review threads: {e}") from e

    # Build snapshot.
    timestamp = datetime.now(timezone.utc).isoformat()
    snapshot = _build_snapshot(state, pr_data, checks, threads, timestamp, report_path)

    # Generate and write report atomically.
    report = generate_report(snapshot)
    report_file = Path(report_path)
    previous_report = report_file.read_bytes() if report_file.exists() else None
    try:
        write_report_atomically(report, report_path)
    except OSError as e:
        raise ReviewSyncError(f"Failed to write report: {e}") from e

    # Build compact state summary.
    last_review_sync = _build_last_review_sync(snapshot)

    # Persist last_review_sync to state (only after all queries and write succeed).
    state.last_review_sync = last_review_sync
    try:
        save_state(state)
    except Exception as e:
        try:
            if previous_report is None:
                report_file.unlink(missing_ok=True)
            else:
                write_report_atomically(previous_report.decode("utf-8"), report_file)
        except Exception:
            pass
        raise ReviewSyncError(f"Failed to save review-sync state: {e}") from e

    return snapshot, last_review_sync
