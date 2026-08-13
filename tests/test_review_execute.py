"""Review-sync orchestration, persistence, and CLI tests."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from osca.cli import main
from osca.models import LifecycleStatus, OSCAState, TargetMetadata, TargetType
from osca.review.execute import ReviewSyncError, review_sync
from osca.review.models import LastReviewSync, ReviewCheck, ReviewComment, ReviewThread
from osca.state import load_state, save_state


def _workspace(tmp_path: Path, target_type=TargetType.PR):
    repo = tmp_path / "repo"
    repo.mkdir()
    workspace = repo / ".osca"
    kind = "pull" if target_type == TargetType.PR else "issues"
    save_state(OSCAState(
        target=TargetMetadata(
            number=7, title="Test", url=f"https://github.com/owner/repo/{kind}/7",
            author="dev", body="", state="OPEN", repository="owner/repo",
            base_ref="main", head_ref="feature",
        ),
        target_type=target_type, repo_path=str(repo), workspace=str(workspace),
        task_path=str(workspace / "task.md"), lifecycle=LifecycleStatus.COMPLETED,
    ))
    return repo, workspace


def _pr_data(number=7):
    return {
        "number": number, "title": "Updated PR", "url": "https://github.com/owner/repo/pull/7",
        "state": "OPEN", "isDraft": False, "reviewDecision": "CHANGES_REQUESTED",
        "mergeStateStatus": "BLOCKED", "baseRefName": "main", "headRefName": "feature",
        "headRefOid": "a" * 40, "author": {"login": "dev"}, "updatedAt": "2026-01-01",
    }


def _check():
    return ReviewCheck("CI", "FAILURE", "fail", "tests", "https://example.com/ci", "failed")


def _thread():
    return ReviewThread(
        False, False, "src/a.py", 3, 2, "RIGHT",
        [ReviewComment("C", "reviewer", "fix it", "https://example.com/c", "now", "now")],
    )


def _sync(workspace, output=None):
    with patch("osca.review.execute.check_gh_available", return_value=True), \
         patch("osca.review.execute.fetch_pr_view", return_value=_pr_data()), \
         patch("osca.review.execute.fetch_pr_checks", return_value=[_check()]), \
         patch("osca.review.execute.fetch_review_threads", return_value=[_thread()]):
        return review_sync(workspace, output)


def test_issue_target_is_refused_before_github_query(tmp_path):
    _, workspace = _workspace(tmp_path, TargetType.ISSUE)
    with patch("osca.review.execute.check_gh_available") as available:
        with pytest.raises(ReviewSyncError, match="pull request"):
            review_sync(workspace)
    available.assert_not_called()


def test_success_persists_summary_without_changing_lifecycle(tmp_path):
    _, workspace = _workspace(tmp_path)
    snapshot, summary = _sync(workspace)
    state = load_state(workspace)
    assert snapshot.number == 7
    assert summary.checks_fail == 1
    assert summary.threads_actionable == 1
    assert state.last_review_sync is not None
    assert state.lifecycle == LifecycleStatus.COMPLETED
    assert Path(summary.report_path).exists()


def test_state_round_trip_preserves_review_bodies(tmp_path):
    _, workspace = _workspace(tmp_path)
    _sync(workspace)
    loaded = load_state(workspace)
    assert loaded.last_review_sync.threads[0].comments[0].body == "fix it"
    assert loaded.last_review_sync.checks[0].bucket == "fail"


def test_old_state_without_review_sync_remains_readable(tmp_path):
    _, workspace = _workspace(tmp_path)
    data = json.loads((workspace / "state.json").read_text(encoding="utf-8"))
    data.pop("last_review_sync", None)
    (workspace / "state.json").write_text(json.dumps(data), encoding="utf-8")
    assert load_state(workspace).last_review_sync is None


def test_query_failure_preserves_previous_state_and_report(tmp_path):
    _, workspace = _workspace(tmp_path)
    report = workspace / "review.md"
    report.write_text("old report", encoding="utf-8")
    state = load_state(workspace)
    state.last_review_sync = LastReviewSync("old", "APPROVED", str(report), checks_pass=1)
    save_state(state)
    before = (workspace / "state.json").read_text(encoding="utf-8")

    with patch("osca.review.execute.check_gh_available", return_value=True), \
         patch("osca.review.execute.fetch_pr_view", side_effect=Exception("boom")):
        with pytest.raises(Exception, match="boom"):
            review_sync(workspace)

    assert (workspace / "state.json").read_text(encoding="utf-8") == before
    assert report.read_text(encoding="utf-8") == "old report"


def test_state_save_failure_restores_previous_report(tmp_path):
    _, workspace = _workspace(tmp_path)
    report = workspace / "review.md"
    report.write_text("old report", encoding="utf-8")
    with patch("osca.review.execute.check_gh_available", return_value=True), \
         patch("osca.review.execute.fetch_pr_view", return_value=_pr_data()), \
         patch("osca.review.execute.fetch_pr_checks", return_value=[_check()]), \
         patch("osca.review.execute.fetch_review_threads", return_value=[_thread()]), \
         patch("osca.review.execute.save_state", side_effect=OSError("disk full")):
        with pytest.raises(ReviewSyncError, match="save review-sync state"):
            review_sync(workspace)
    assert report.read_text(encoding="utf-8") == "old report"


def test_mismatched_pr_number_is_rejected(tmp_path):
    _, workspace = _workspace(tmp_path)
    with patch("osca.review.execute.check_gh_available", return_value=True), \
         patch("osca.review.execute.fetch_pr_view", return_value=_pr_data(8)):
        with pytest.raises(ReviewSyncError, match="workspace targets #7"):
            review_sync(workspace)


def test_cli_and_status_output(tmp_path, capsys):
    _, workspace = _workspace(tmp_path)
    with patch("osca.cli.review_sync", side_effect=lambda **kwargs: _sync(workspace)):
        assert main(["review-sync", "--workspace", str(workspace)]) == 0
    output = capsys.readouterr().out
    assert "Checks: 0 pass, 1 fail" in output
    assert "Threads: 1 actionable" in output
    assert main(["status", "--workspace", str(workspace)]) == 0
    status = capsys.readouterr().out
    assert "Last review-sync:" in status
    assert "CHANGES_REQUESTED" in status


def test_cli_returns_1_and_130(tmp_path, capsys):
    _, workspace = _workspace(tmp_path)
    with patch("osca.cli.review_sync", side_effect=ReviewSyncError("no auth")):
        assert main(["review-sync", "--workspace", str(workspace)]) == 1
    assert "no auth" in capsys.readouterr().err
    with patch("osca.cli.review_sync", side_effect=KeyboardInterrupt):
        assert main(["review-sync", "--workspace", str(workspace)]) == 130
