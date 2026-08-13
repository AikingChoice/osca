"""Tests for classification matrix."""

import pytest

from pr_verifier.classifier import Classification, classify
from pr_verifier.runner import RunSummary, CommandResult, CommandStatus


def _summary(*statuses: CommandStatus) -> RunSummary:
    """Build a RunSummary from a sequence of statuses."""
    results = [
        CommandResult(name=f"cmd{i}", command="echo ok", status=s)
        for i, s in enumerate(statuses)
    ]
    return RunSummary(results=results)


class TestClassify:
    """Test the full classification matrix."""

    def test_not_run_when_both_none(self):
        assert classify(None, None) == Classification.NOT_RUN

    def test_not_run_when_candidate_none(self):
        base = _summary(CommandStatus.PASSED)
        assert classify(base, None) == Classification.NOT_RUN

    def test_not_run_when_base_none(self):
        cand = _summary(CommandStatus.PASSED)
        assert classify(None, cand) == Classification.NOT_RUN

    def test_not_run_when_all_skipped(self):
        base = _summary(CommandStatus.SKIPPED)
        cand = _summary(CommandStatus.SKIPPED)
        assert classify(base, cand) == Classification.NOT_RUN

    def test_passed_candidate_passes(self):
        base = _summary(CommandStatus.PASSED)
        cand = _summary(CommandStatus.PASSED)
        assert classify(base, cand) == Classification.PASSED

    def test_passed_candidate_passes_base_fails(self):
        """Candidate passes but base fails -> BASELINE_FAILED."""
        base = _summary(CommandStatus.FAILED)
        cand = _summary(CommandStatus.PASSED)
        assert classify(base, cand) == Classification.BASELINE_FAILED

    def test_candidate_failed(self):
        base = _summary(CommandStatus.PASSED)
        cand = _summary(CommandStatus.FAILED)
        assert classify(base, cand) == Classification.CANDIDATE_FAILED

    def test_both_failed(self):
        base = _summary(CommandStatus.FAILED)
        cand = _summary(CommandStatus.FAILED)
        assert classify(base, cand) == Classification.BOTH_FAILED

    def test_candidate_timeout_counts_as_fail(self):
        base = _summary(CommandStatus.PASSED)
        cand = _summary(CommandStatus.TIMEOUT)
        assert classify(base, cand) == Classification.CANDIDATE_FAILED

    def test_mixed_statuses_candidate_has_failure(self):
        base = _summary(CommandStatus.PASSED, CommandStatus.PASSED)
        cand = _summary(CommandStatus.PASSED, CommandStatus.FAILED)
        assert classify(base, cand) == Classification.CANDIDATE_FAILED

    def test_mixed_statuses_base_has_failure(self):
        base = _summary(CommandStatus.PASSED, CommandStatus.FAILED)
        cand = _summary(CommandStatus.PASSED, CommandStatus.PASSED)
        assert classify(base, cand) == Classification.BASELINE_FAILED
