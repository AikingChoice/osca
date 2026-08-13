"""Tests for OSCA state persistence, round-trip, and atomic saves."""

import json
import os
from pathlib import Path

import pytest

from osca.models import (
    AgentStatus,
    LifecycleStatus,
    OSCAState,
    RunRecord,
    TargetMetadata,
    TargetType,
    CommandClassification,
    CommandSummary,
    OverallClassification,
    VerificationRecord,
)
from osca.state import (
    load_state,
    save_state,
    state_exists,
    state_file_path,
    update_lifecycle,
)


def _make_state(**overrides) -> OSCAState:
    """Build a sample OSCAState with sensible defaults."""
    defaults = dict(
        target=TargetMetadata(
            number=42,
            title="Test Issue",
            url="https://github.com/owner/repo/issues/42",
            author="tester",
            body="Fix this please",
            state="OPEN",
            repository="owner/repo",
        ),
        target_type=TargetType.ISSUE,
        repo_path="/tmp/repo",
        workspace="/tmp/repo/.osca",
        task_path="/tmp/repo/.osca/task.md",
        lifecycle=LifecycleStatus.READY,
    )
    defaults.update(overrides)
    return OSCAState(**defaults)


class TestStateRoundTrip:
    """Test serialization and deserialization of state."""

    def test_round_trip_minimal(self, tmp_path):
        ws = str(tmp_path / "ws")
        state = _make_state(workspace=ws)
        save_state(state)
        loaded = load_state(ws)

        assert loaded.target.number == 42
        assert loaded.target.title == "Test Issue"
        assert loaded.target_type == TargetType.ISSUE
        assert loaded.lifecycle == LifecycleStatus.READY
        assert loaded.last_run is None

    def test_round_trip_with_last_run(self, tmp_path):
        ws = str(tmp_path / "ws")
        record = RunRecord(
            agent_name="claude",
            status=AgentStatus.COMPLETED,
            exit_code=0,
            started_at="2025-01-01T00:00:00Z",
            completed_at="2025-01-01T00:01:00Z",
            duration_seconds=60.0,
            stdout_file="/tmp/stdout.txt",
            stderr_file=None,
            changed_files=["a.py", "b.py"],
            command_description="claude --print",
        )
        state = _make_state(
            workspace=ws,
            lifecycle=LifecycleStatus.COMPLETED,
            last_run=record,
        )
        save_state(state)
        loaded = load_state(ws)

        assert loaded.lifecycle == LifecycleStatus.COMPLETED
        assert loaded.last_run is not None
        assert loaded.last_run.agent_name == "claude"
        assert loaded.last_run.status == AgentStatus.COMPLETED
        assert loaded.last_run.exit_code == 0
        assert loaded.last_run.duration_seconds == 60.0
        assert loaded.last_run.changed_files == ["a.py", "b.py"]

    def test_round_trip_pr_target(self, tmp_path):
        ws = str(tmp_path / "ws")
        target = TargetMetadata(
            number=10,
            title="Add feature",
            url="https://github.com/org/project/pull/10",
            author="dev",
            body="",
            state="OPEN",
            repository="org/project",
            base_ref="main",
            head_ref="feature",
        )
        state = _make_state(
            target=target,
            target_type=TargetType.PR,
            workspace=ws,
        )
        save_state(state)
        loaded = load_state(ws)

        assert loaded.target_type == TargetType.PR
        assert loaded.target.base_ref == "main"
        assert loaded.target.head_ref == "feature"

    def test_round_trip_with_verification_statuses(self, tmp_path):
        ws = str(tmp_path / "ws")
        verification = VerificationRecord(
            overall=OverallClassification.CANDIDATE_FAILED,
            timestamp="2026-08-13T00:00:00+00:00",
            report_path="/tmp/report.md",
            config_path="/tmp/osca.verify.toml",
            candidate_head="a" * 40,
            base_ref="origin/main",
            base_commit="b" * 40,
            merge_base="c" * 40,
            dirty=True,
            target_repository="owner/repo",
            target_url="https://github.com/owner/repo/pull/42",
            target_title="Test PR",
            target_number=42,
            commands=[CommandSummary(
                name="tests",
                argv=["python", "-m", "pytest"],
                classification=CommandClassification.CANDIDATE_FAILED,
                candidate_status="timeout",
                baseline_status="passed",
            )],
        )
        save_state(_make_state(workspace=ws, last_verification=verification))

        loaded = load_state(ws)
        assert loaded.last_verification is not None
        assert loaded.last_verification.target_repository == "owner/repo"
        assert loaded.last_verification.commands[0].candidate_status == "timeout"
        assert loaded.last_verification.commands[0].baseline_status == "passed"


class TestInvalidState:
    """Test loading invalid state files."""

    def test_missing_state_file(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="No OSCA state found"):
            load_state(str(tmp_path / "nonexistent"))

    def test_corrupt_json(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "state.json").write_text("not json {{{", encoding="utf-8")

        with pytest.raises(ValueError, match="Corrupt state file"):
            load_state(str(ws))

    def test_missing_required_fields(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "state.json").write_text('{"target": {}}', encoding="utf-8")

        with pytest.raises(ValueError, match="Invalid state data"):
            load_state(str(ws))

    def test_invalid_enum_values(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "state.json").write_text(
            json.dumps({
                "target": {
                    "number": 1, "title": "t", "url": "u",
                    "author": "a", "body": "", "state": "",
                    "repository": "r",
                },
                "target_type": "invalid_type",
                "repo_path": "/tmp",
                "workspace": str(ws),
                "task_path": "/tmp/task.md",
                "lifecycle": "ready",
            }),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="Invalid state data"):
            load_state(str(ws))

    def test_old_verification_summary_without_statuses_is_readable(self, tmp_path):
        ws = tmp_path / "ws"
        state = _make_state(workspace=str(ws))
        data = state.to_dict()
        data["last_verification"] = {
            "overall": "passed",
            "timestamp": "2026-08-13T00:00:00+00:00",
            "report_path": "/tmp/report.md",
            "config_path": "/tmp/osca.verify.toml",
            "candidate_head": "a" * 40,
            "base_ref": "origin/main",
            "base_commit": "b" * 40,
            "merge_base": "c" * 40,
            "dirty": False,
            "commands": [{
                "name": "tests",
                "argv": ["python", "-m", "pytest"],
                "classification": "passed",
                "candidate_exit_code": 0,
                "baseline_exit_code": 0,
            }],
        }
        ws.mkdir()
        (ws / "state.json").write_text(json.dumps(data), encoding="utf-8")

        loaded = load_state(ws)
        assert loaded.last_verification is not None
        assert loaded.last_verification.commands[0].candidate_status == "unknown"


class TestAtomicSave:
    """Test that saves are atomic (no temp files left behind)."""

    def test_no_temp_file_after_save(self, tmp_path):
        ws = str(tmp_path / "ws")
        state = _make_state(workspace=ws)
        save_state(state)

        # Only state.json should exist, no .state_* temp files.
        ws_path = Path(ws)
        files = list(ws_path.iterdir())
        assert len(files) == 1
        assert files[0].name == "state.json"

    def test_save_creates_workspace_dir(self, tmp_path):
        ws = str(tmp_path / "nested" / "deep" / "ws")
        state = _make_state(workspace=ws)
        save_state(state)

        assert (Path(ws) / "state.json").exists()

    def test_save_overwrites_existing(self, tmp_path):
        ws = str(tmp_path / "ws")
        state1 = _make_state(
            workspace=ws,
            target=TargetMetadata(
                number=1, title="First", url="u", author="a",
                body="", state="", repository="r",
            ),
        )
        save_state(state1)

        state2 = _make_state(
            workspace=ws,
            target=TargetMetadata(
                number=2, title="Second", url="u", author="a",
                body="", state="", repository="r",
            ),
        )
        save_state(state2)

        loaded = load_state(ws)
        assert loaded.target.number == 2
        assert loaded.target.title == "Second"

    def test_state_file_is_valid_json(self, tmp_path):
        ws = str(tmp_path / "ws")
        state = _make_state(workspace=ws)
        save_state(state)

        path = state_file_path(ws)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert "target" in data
        assert "lifecycle" in data


class TestStateExists:
    """Test state_exists check."""

    def test_exists_after_save(self, tmp_path):
        ws = str(tmp_path / "ws")
        assert not state_exists(ws)
        save_state(_make_state(workspace=ws))
        assert state_exists(ws)

    def test_not_exists_for_empty_dir(self, tmp_path):
        assert not state_exists(str(tmp_path / "empty"))


class TestUpdateLifecycle:
    """Test lifecycle transitions via update_lifecycle."""

    def test_update_to_running(self, tmp_path):
        ws = str(tmp_path / "ws")
        save_state(_make_state(workspace=ws))

        state = update_lifecycle(ws, LifecycleStatus.RUNNING)
        assert state.lifecycle == LifecycleStatus.RUNNING

    def test_update_to_completed_with_record(self, tmp_path):
        ws = str(tmp_path / "ws")
        save_state(_make_state(workspace=ws))

        record = RunRecord(
            agent_name="claude",
            status=AgentStatus.COMPLETED,
            exit_code=0,
            duration_seconds=5.0,
        )
        state = update_lifecycle(ws, LifecycleStatus.COMPLETED, last_run=record)
        assert state.lifecycle == LifecycleStatus.COMPLETED
        assert state.last_run is not None
        assert state.last_run.agent_name == "claude"

    def test_full_lifecycle(self, tmp_path):
        ws = str(tmp_path / "ws")
        save_state(_make_state(workspace=ws))

        update_lifecycle(ws, LifecycleStatus.RUNNING)
        update_lifecycle(ws, LifecycleStatus.FAILED)

        final = load_state(ws)
        assert final.lifecycle == LifecycleStatus.FAILED
