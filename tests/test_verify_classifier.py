"""Tests for verification classification: per-command and overall."""

import pytest

from osca.models import CommandClassification, OverallClassification
from osca.verify.classifier import (
    classify_command,
    classify_overall,
    failure_fingerprint,
    _normalize_output,
)
from osca.verify.runner import CommandResult, CommandStatus


def _make_result(
    status: CommandStatus = CommandStatus.PASSED,
    exit_code: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> CommandResult:
    """Build a CommandResult with defaults."""
    return CommandResult(
        name="test",
        argv=["test"],
        status=status,
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
    )


class TestNormalizeOutput:
    """Test output normalization for fingerprinting."""

    def test_normalizes_crlf(self):
        assert _normalize_output("a\r\nb\r\nc") == "a\nb\nc"

    def test_normalizes_cr(self):
        assert _normalize_output("a\rb\rc") == "a\nb\nc"

    def test_strips_whitespace(self):
        assert _normalize_output("  hello  ") == "hello"

    def test_replaces_repo_path(self):
        assert _normalize_output(
            "error at /home/user/repo/src/main.py",
            repo_path="/home/user/repo",
        ) == "error at <REPO>/src/main.py"


class TestFailureFingerprint:
    """Test deterministic failure fingerprinting."""

    def test_same_output_same_fingerprint(self):
        r1 = _make_result(stdout="error line 1", stderr="traceback")
        r2 = _make_result(stdout="error line 1", stderr="traceback")
        assert failure_fingerprint(r1) == failure_fingerprint(r2)

    def test_different_output_different_fingerprint(self):
        r1 = _make_result(stdout="error A", stderr="")
        r2 = _make_result(stdout="error B", stderr="")
        assert failure_fingerprint(r1) != failure_fingerprint(r2)

    def test_path_normalization_makes_same(self):
        r1 = _make_result(stdout="error at /tmp/repo1/src.py", stderr="")
        r2 = _make_result(stdout="error at /tmp/repo2/src.py", stderr="")
        fp1 = failure_fingerprint(r1, repo_path="/tmp/repo1")
        fp2 = failure_fingerprint(r2, repo_path="/tmp/repo2")
        assert fp1 == fp2

    def test_line_ending_normalization(self):
        r1 = _make_result(stdout="a\r\nb", stderr="")
        r2 = _make_result(stdout="a\nb", stderr="")
        assert failure_fingerprint(r1) == failure_fingerprint(r2)

    def test_returns_hex_string(self):
        r = _make_result(stdout="test", stderr="")
        fp = failure_fingerprint(r)
        assert len(fp) == 64  # SHA-256 hex length
        assert all(c in "0123456789abcdef" for c in fp)


class TestClassifyCommand:
    """Test per-command classification."""

    def test_both_pass(self):
        cand = _make_result(status=CommandStatus.PASSED)
        base = _make_result(status=CommandStatus.PASSED)
        assert classify_command(cand, base) == CommandClassification.PASSED

    def test_candidate_fails_baseline_passes(self):
        cand = _make_result(status=CommandStatus.FAILED, exit_code=1)
        base = _make_result(status=CommandStatus.PASSED)
        assert classify_command(cand, base) == CommandClassification.CANDIDATE_FAILED

    def test_candidate_passes_baseline_fails(self):
        cand = _make_result(status=CommandStatus.PASSED)
        base = _make_result(status=CommandStatus.FAILED, exit_code=1)
        assert classify_command(cand, base) == CommandClassification.BASELINE_FAILED

    def test_candidate_timeout_baseline_passes(self):
        cand = _make_result(status=CommandStatus.TIMEOUT, exit_code=None)
        base = _make_result(status=CommandStatus.PASSED)
        assert classify_command(cand, base) == CommandClassification.CANDIDATE_FAILED

    def test_both_fail_same_exit_and_output(self):
        cand = _make_result(
            status=CommandStatus.FAILED, exit_code=1,
            stdout="same error", stderr="same trace",
        )
        base = _make_result(
            status=CommandStatus.FAILED, exit_code=1,
            stdout="same error", stderr="same trace",
        )
        assert classify_command(cand, base) == CommandClassification.BOTH_FAILED_SAME

    def test_both_fail_different_exit_code(self):
        cand = _make_result(
            status=CommandStatus.FAILED, exit_code=1,
            stdout="error", stderr="",
        )
        base = _make_result(
            status=CommandStatus.FAILED, exit_code=2,
            stdout="error", stderr="",
        )
        assert classify_command(cand, base) == CommandClassification.BOTH_FAILED_DIFFERENT

    def test_both_fail_different_output(self):
        cand = _make_result(
            status=CommandStatus.FAILED, exit_code=1,
            stdout="error A", stderr="",
        )
        base = _make_result(
            status=CommandStatus.FAILED, exit_code=1,
            stdout="error B", stderr="",
        )
        assert classify_command(cand, base) == CommandClassification.BOTH_FAILED_DIFFERENT

    def test_both_timeout_same_output(self):
        cand = _make_result(
            status=CommandStatus.TIMEOUT, exit_code=None,
            stdout="", stderr="Timed out after 10s",
        )
        base = _make_result(
            status=CommandStatus.TIMEOUT, exit_code=None,
            stdout="", stderr="Timed out after 10s",
        )
        assert classify_command(cand, base) == CommandClassification.BOTH_FAILED_SAME

    def test_timeout_and_failure_are_different(self):
        cand = _make_result(
            status=CommandStatus.TIMEOUT, exit_code=None, stderr="same"
        )
        base = _make_result(
            status=CommandStatus.FAILED, exit_code=None, stderr="same"
        )
        assert classify_command(cand, base) == CommandClassification.BOTH_FAILED_DIFFERENT

    def test_path_normalized_fingerprint(self):
        """Absolute paths in output are normalized before comparing."""
        cand = _make_result(
            status=CommandStatus.FAILED, exit_code=1,
            stdout="error at /home/user/repo/src.py", stderr="",
        )
        base = _make_result(
            status=CommandStatus.FAILED, exit_code=1,
            stdout="error at /tmp/other/src.py", stderr="",
        )
        # With repo_path normalization, these should match.
        assert classify_command(
            cand,
            base,
            candidate_repo_path="/home/user/repo",
            baseline_repo_path="/tmp/other",
        ) == CommandClassification.BOTH_FAILED_SAME


class TestClassifyOverall:
    """Test overall classification with precedence rules."""

    def test_empty_is_not_run(self):
        assert classify_overall([]) == OverallClassification.NOT_RUN

    def test_all_not_run(self):
        assert classify_overall([
            CommandClassification.NOT_RUN,
            CommandClassification.NOT_RUN,
        ]) == OverallClassification.NOT_RUN

    def test_all_passed(self):
        assert classify_overall([
            CommandClassification.PASSED,
            CommandClassification.PASSED,
        ]) == OverallClassification.PASSED

    def test_candidate_failed_wins(self):
        """candidate_failed has highest precedence."""
        assert classify_overall([
            CommandClassification.PASSED,
            CommandClassification.CANDIDATE_FAILED,
            CommandClassification.BASELINE_FAILED,
            CommandClassification.BOTH_FAILED_DIFFERENT,
        ]) == OverallClassification.CANDIDATE_FAILED

    def test_inconclusive_over_baseline(self):
        """inconclusive (both_failed_different) beats baseline_failed."""
        assert classify_overall([
            CommandClassification.PASSED,
            CommandClassification.BOTH_FAILED_DIFFERENT,
            CommandClassification.BASELINE_FAILED,
        ]) == OverallClassification.INCONCLUSIVE

    def test_baseline_failed_over_passed(self):
        assert classify_overall([
            CommandClassification.PASSED,
            CommandClassification.BASELINE_FAILED,
        ]) == OverallClassification.BASELINE_FAILED

    def test_both_failed_same_is_baseline(self):
        """both_failed_same counts as baseline_failed overall."""
        assert classify_overall([
            CommandClassification.PASSED,
            CommandClassification.BOTH_FAILED_SAME,
        ]) == OverallClassification.BASELINE_FAILED

    def test_single_candidate_failed(self):
        assert classify_overall([
            CommandClassification.CANDIDATE_FAILED,
        ]) == OverallClassification.CANDIDATE_FAILED

    def test_single_passed(self):
        assert classify_overall([
            CommandClassification.PASSED,
        ]) == OverallClassification.PASSED

    def test_mixed_passed_and_baseline(self):
        assert classify_overall([
            CommandClassification.PASSED,
            CommandClassification.BASELINE_FAILED,
            CommandClassification.PASSED,
        ]) == OverallClassification.BASELINE_FAILED
