"""Tests for review classification counts and safe Markdown output."""

from pathlib import Path

from osca.review.models import ReviewCheck, ReviewComment, ReviewSnapshot, ReviewThread
from osca.review.report import (
    _collect_check_counts,
    _collect_thread_counts,
    generate_report,
    write_report_atomically,
)


def _thread(resolved=False, outdated=False, body="normal"):
    return ReviewThread(
        is_resolved=resolved, is_outdated=outdated,
        path="src/a|b`#<x>.py", line=9, original_line=8, diff_side="RIGHT",
        comments=[ReviewComment(
            id="C", author="<admin>|#", body=body,
            url="https://github.com/o/r/pull/7#discussion_r1",
            created_at="2026-01-01", updated_at="2026-01-01",
        )],
    )


def _snapshot():
    return ReviewSnapshot(
        timestamp="2026-01-01T00:00:00Z", number=7,
        title="# Heading | <script>alert(1)</script> `x`",
        url="https://github.com/o/r/pull/7", state="OPEN", is_draft=False,
        review_decision="CHANGES_REQUESTED", merge_state_status="BLOCKED",
        base_ref_name="main", head_ref_name="feature", head_ref_oid="abc123",
        author="dev", updated_at="2026-01-01",
        checks=[
            ReviewCheck("pass", "SUCCESS", "pass", "CI", "", ""),
            ReviewCheck("fail|<b>", "FAILURE", "fail", "CI", "javascript:bad", "bad"),
            ReviewCheck("new", "ODD", "future", "", "", ""),
        ],
        threads=[_thread(), _thread(outdated=True), _thread(resolved=True)],
    )


def test_counts_are_conservative_and_ordering_is_actionable_first():
    snapshot = _snapshot()
    assert _collect_check_counts(snapshot.checks) == {
        "pass": 1, "fail": 1, "pending": 0,
        "skipping": 0, "cancel": 0, "unknown": 1,
    }
    assert _collect_thread_counts(snapshot.threads) == {
        "actionable": 1, "outdated": 1, "resolved": 1,
    }
    report = generate_report(snapshot)
    assert report.index("### Unresolved Actionable") < report.index("### Unresolved Outdated")
    assert report.index("### Unresolved Outdated") < report.index("### Resolved")


def test_untrusted_markdown_html_and_fences_cannot_break_structure():
    snapshot = _snapshot()
    snapshot.threads[0].comments[0].body = "# injected\n<script>x</script>\n```\ncode\n```"
    report = generate_report(snapshot)
    assert "# Review: PR" not in report
    assert "<script>" not in report.split("## Review Threads")[0]
    assert "javascript:bad" not in report
    assert "    # injected" in report
    assert "    &lt;script&gt;x&lt;/script&gt;" in report
    assert "    ```" in report
    assert "fail\\|&lt;b&gt;" in report


def test_change_requested_and_limitation_are_explicit():
    report = generate_report(_snapshot())
    assert "CHANGES\\_REQUESTED" in report
    assert "General PR conversation comments are not included" in report
    assert "Resolved and outdated threads" in report


def test_atomic_write_leaves_no_temp_file(tmp_path):
    path = tmp_path / "nested" / "review.md"
    write_report_atomically("report", path)
    assert path.read_text(encoding="utf-8") == "report"
    assert [item.name for item in path.parent.iterdir()] == ["review.md"]
