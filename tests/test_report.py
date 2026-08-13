"""Tests for report generation key fields."""

import pytest

from pr_verifier.classifier import Classification
from pr_verifier.github import PRMetadata
from pr_verifier.report import generate_report, _classification_label, _format_command_result
from pr_verifier.runner import RunSummary, CommandResult, CommandStatus


def _sample_pr(**overrides) -> PRMetadata:
    """Build a sample PRMetadata with sensible defaults."""
    defaults = dict(
        number=99,
        title="Add feature X",
        url="https://github.com/acme/app/pull/99",
        author="dev",
        base_ref="main",
        head_ref="feature-x",
        repository="acme/app",
        owner="acme",
        repo="app",
    )
    defaults.update(overrides)
    return PRMetadata(**defaults)


class TestGenerateReport:
    """Test that generated reports contain expected key fields."""

    def test_contains_pr_metadata(self):
        pr = _sample_pr()
        report = generate_report(pr, Classification.NOT_RUN, None, None)

        assert "acme/app" in report
        assert "#99" in report
        assert "Add feature X" in report
        assert "dev" in report
        assert "main" in report
        assert "feature-x" in report

    def test_contains_classification(self):
        pr = _sample_pr()
        report = generate_report(pr, Classification.PASSED, None, None)

        assert "[pass] Passed" in report

    def test_contains_candidate_failed_label(self):
        pr = _sample_pr()
        report = generate_report(pr, Classification.CANDIDATE_FAILED, None, None)

        assert "[fail] Candidate Failed" in report

    def test_contains_baseline_failed_label(self):
        pr = _sample_pr()
        report = generate_report(pr, Classification.BASELINE_FAILED, None, None)

        assert "[warn] Baseline Failed" in report

    def test_contains_both_failed_label(self):
        pr = _sample_pr()
        report = generate_report(pr, Classification.BOTH_FAILED, None, None)

        assert "[fail] Both Failed" in report

    def test_contains_not_run_label(self):
        pr = _sample_pr()
        report = generate_report(pr, Classification.NOT_RUN, None, None)

        assert "[skip] Not Run" in report

    def test_commands_planned_section(self):
        pr = _sample_pr()
        report = generate_report(
            pr, Classification.NOT_RUN, None, None,
            commands_planned=["pytest", "ruff check ."],
        )

        assert "pytest" in report
        assert "ruff check ." in report

    def test_candidate_results_with_pass(self):
        pr = _sample_pr()
        summary = RunSummary(results=[
            CommandResult(name="tests", command="pytest", status=CommandStatus.PASSED, duration_seconds=1.5),
        ])
        report = generate_report(pr, Classification.PASSED, None, summary)

        assert "[pass]" in report
        assert "tests" in report

    def test_candidate_results_with_fail_includes_stderr(self):
        pr = _sample_pr()
        summary = RunSummary(results=[
            CommandResult(
                name="tests", command="pytest",
                status=CommandStatus.FAILED, exit_code=1,
                stderr="AssertionError: expected 1 got 2",
                duration_seconds=0.5,
            ),
        ])
        report = generate_report(pr, Classification.CANDIDATE_FAILED, None, summary)

        assert "[fail]" in report
        assert "AssertionError" in report

    def test_no_commands_executed_message(self):
        pr = _sample_pr()
        report = generate_report(pr, Classification.NOT_RUN, None, None)

        assert "No commands executed." in report

    def test_not_run_notes(self):
        pr = _sample_pr()
        report = generate_report(pr, Classification.NOT_RUN, None, None)

        assert "MVP" in report

    def test_report_url_is_link(self):
        pr = _sample_pr()
        report = generate_report(pr, Classification.NOT_RUN, None, None)

        assert "https://github.com/acme/app/pull/99" in report


class TestClassificationLabel:
    """Test _classification_label returns correct ASCII labels."""

    def test_all_labels_are_ascii(self):
        for c in Classification:
            label = _classification_label(c)
            assert all(ord(ch) < 128 for ch in label), f"Non-ASCII in label for {c}: {label}"

    def test_passed_label(self):
        assert _classification_label(Classification.PASSED) == "[pass] Passed"

    def test_candidate_failed_label(self):
        assert _classification_label(Classification.CANDIDATE_FAILED) == "[fail] Candidate Failed"

    def test_baseline_failed_label(self):
        assert _classification_label(Classification.BASELINE_FAILED) == "[warn] Baseline Failed"

    def test_both_failed_label(self):
        assert _classification_label(Classification.BOTH_FAILED) == "[fail] Both Failed"

    def test_not_run_label(self):
        assert _classification_label(Classification.NOT_RUN) == "[skip] Not Run"


class TestFormatCommandResult:
    """Test _format_command_result output."""

    def test_none_summary(self):
        assert _format_command_result("test", None) == "No commands executed."

    def test_empty_results(self):
        assert _format_command_result("test", RunSummary(results=[])) == "No commands executed."

    def test_pass_result_contains_pass(self):
        summary = RunSummary(results=[
            CommandResult(name="check", command="echo ok", status=CommandStatus.PASSED, duration_seconds=0.3),
        ])
        output = _format_command_result("test", summary)
        assert "[pass]" in output
        assert "check" in output

    def test_timeout_result_contains_stderr(self):
        summary = RunSummary(results=[
            CommandResult(
                name="slow", command="sleep 999",
                status=CommandStatus.TIMEOUT,
                stderr="Timed out after 10s",
                duration_seconds=10.0,
            ),
        ])
        output = _format_command_result("test", summary)
        assert "[timeout]" in output
        assert "Timed out" in output
