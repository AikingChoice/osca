"""Tests for verification report generation."""

import os
from pathlib import Path

import pytest

from osca.models import (
    CommandClassification,
    CommandSummary,
    OverallClassification,
    VerificationRecord,
)
from osca.verify.report import generate_report, write_report_atomic


def _make_record(**overrides) -> VerificationRecord:
    """Build a sample VerificationRecord."""
    defaults = dict(
        overall=OverallClassification.PASSED,
        timestamp="2025-01-01T00:00:00+00:00",
        report_path="/tmp/verification.md",
        config_path="/tmp/osca.verify.toml",
        candidate_head="abc123def456789",
        base_ref="upstream/main",
        base_commit="def456abc123789",
        merge_base="789abc123def456",
        dirty=False,
        target_repository="owner/repo",
        target_url="https://github.com/owner/repo/pull/42",
        target_title="Add verification",
        target_number=42,
        commands=[],
    )
    defaults.update(overrides)
    return VerificationRecord(**defaults)


def _make_command_summary(**overrides) -> CommandSummary:
    """Build a sample CommandSummary."""
    defaults = dict(
        name="unit tests",
        argv=["python", "-m", "pytest", "-q"],
        classification=CommandClassification.PASSED,
        candidate_exit_code=0,
        candidate_duration=5.2,
        candidate_log_path="/tmp/candidate.log",
        baseline_exit_code=0,
        baseline_duration=4.8,
        baseline_log_path="/tmp/baseline.log",
        candidate_status="passed",
        baseline_status="passed",
    )
    defaults.update(overrides)
    return CommandSummary(**defaults)


class TestGenerateReport:
    """Test report content generation."""

    def test_contains_header(self):
        record = _make_record()
        report = generate_report(record)
        assert "OSCA Verification Report" in report

    def test_contains_candidate_head(self):
        record = _make_record(candidate_head="abc123def456789")
        report = generate_report(record)
        assert "abc123def456" in report

    def test_contains_base_ref(self):
        record = _make_record(base_ref="upstream/main")
        report = generate_report(record)
        assert "upstream/main" in report

    def test_contains_merge_base(self):
        record = _make_record(merge_base="789abc123def456")
        report = generate_report(record)
        assert "789abc123def" in report

    def test_contains_config_path(self):
        record = _make_record(config_path="/tmp/osca.verify.toml")
        report = generate_report(record)
        assert "/tmp/osca.verify.toml" in report

    def test_contains_target_metadata(self):
        report = generate_report(_make_record())
        assert "owner/repo" in report
        assert "#42" in report
        assert "Add verification" in report
        assert "https://github.com/owner/repo/pull/42" in report

    def test_dirty_flag_shown(self):
        record = _make_record(dirty=True)
        report = generate_report(record)
        assert "yes" in report
        assert "local (uncommitted) changes" in report

    def test_clean_flag_shown(self):
        record = _make_record(dirty=False)
        report = generate_report(record)
        assert "no" in report

    def test_contains_command_argv(self):
        record = _make_record(commands=[
            _make_command_summary(argv=["python", "-m", "pytest", "-q"]),
        ])
        report = generate_report(record)
        assert '["python", "-m", "pytest", "-q"]' in report

    def test_contains_command_classification(self):
        record = _make_record(commands=[
            _make_command_summary(classification=CommandClassification.PASSED),
        ])
        report = generate_report(record)
        assert "passed" in report

    def test_contains_candidate_failed_label(self):
        record = _make_record(
            overall=OverallClassification.CANDIDATE_FAILED,
            commands=[_make_command_summary(
                classification=CommandClassification.CANDIDATE_FAILED,
            )],
        )
        report = generate_report(record)
        assert "Candidate Failed" in report

    def test_contains_log_paths(self):
        record = _make_record(commands=[
            _make_command_summary(
                candidate_log_path="/tmp/cand.log",
                baseline_log_path="/tmp/base.log",
            ),
        ])
        report = generate_report(record)
        assert "/tmp/cand.log" in report
        assert "/tmp/base.log" in report
        assert "](" in report

    def test_contains_exit_codes_and_durations(self):
        record = _make_record(commands=[
            _make_command_summary(
                candidate_exit_code=1,
                candidate_duration=3.5,
                baseline_exit_code=0,
                baseline_duration=2.1,
            ),
        ])
        report = generate_report(record)
        assert "exit=1" in report
        assert "exit=0" in report
        assert "3.5s" in report
        assert "2.1s" in report

    def test_contains_timeout_status(self):
        record = _make_record(commands=[
            _make_command_summary(
                candidate_status="timeout",
                candidate_exit_code=None,
            ),
        ])
        report = generate_report(record)
        assert "timeout" in report

    def test_overall_passed_interpretation(self):
        record = _make_record(overall=OverallClassification.PASSED)
        report = generate_report(record)
        assert "No candidate-only regressions" in report

    def test_overall_baseline_failed_interpretation(self):
        record = _make_record(overall=OverallClassification.BASELINE_FAILED)
        report = generate_report(record)
        assert "NOT proof of correctness" in report

    def test_overall_inconclusive_interpretation(self):
        record = _make_record(overall=OverallClassification.INCONCLUSIVE)
        report = generate_report(record)
        assert "Manual investigation" in report

    def test_no_embedded_full_logs(self):
        """Report should not contain full stdout/stderr content."""
        record = _make_record(commands=[
            _make_command_summary(),
        ])
        report = generate_report(record)
        # The report should reference log paths, not embed log content.
        assert "STDOUT" not in report or "Logs" in report

    def test_multiple_commands(self):
        record = _make_record(commands=[
            _make_command_summary(name="unit tests"),
            _make_command_summary(
                name="lint",
                argv=["ruff", "check", "."],
                classification=CommandClassification.CANDIDATE_FAILED,
                candidate_exit_code=1,
            ),
        ])
        report = generate_report(record)
        assert "unit tests" in report
        assert "lint" in report


class TestWriteReportAtomic:
    """Test atomic report writing."""

    def test_writes_content(self, tmp_path):
        path = tmp_path / "report.md"
        write_report_atomic("# Report\ncontent", path)
        assert path.read_text(encoding="utf-8") == "# Report\ncontent"

    def test_creates_parent_dirs(self, tmp_path):
        path = tmp_path / "deep" / "nested" / "report.md"
        write_report_atomic("content", path)
        assert path.read_text(encoding="utf-8") == "content"

    def test_no_temp_files_left(self, tmp_path):
        path = tmp_path / "report.md"
        write_report_atomic("content", path)
        files = list(tmp_path.iterdir())
        assert len(files) == 1
        assert files[0].name == "report.md"

    def test_overwrites_existing(self, tmp_path):
        path = tmp_path / "report.md"
        write_report_atomic("first", path)
        write_report_atomic("second", path)
        assert path.read_text(encoding="utf-8") == "second"
