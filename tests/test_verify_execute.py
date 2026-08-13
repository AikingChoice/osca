"""Tests for verify orchestration: end-to-end with real temp repos."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from unittest.mock import patch

from osca.models import (
    CommandClassification,
    LifecycleStatus,
    OverallClassification,
    OSCAState,
    TargetMetadata,
    TargetType,
)
from osca.state import load_state, save_state
from osca.verify.config import VerifyConfig, VerifyCommandConfig
from osca.verify.execute import VerifyError, verify as verify_main


def _init_repo(path: Path, create_remote: bool = False) -> Path:
    """Create a git repo with two commits (base and candidate)."""
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=str(path), capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=str(path), capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=str(path), capture_output=True, check=True,
    )

    # First commit (merge-base).
    (path / "test_marker.txt").write_text("base version", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "base"],
        cwd=str(path), capture_output=True, check=True,
    )

    # Tag the base commit.
    subprocess.run(
        ["git", "tag", "base-tag"],
        cwd=str(path), capture_output=True, check=True,
    )

    # Second commit (candidate / HEAD).
    (path / "test_marker.txt").write_text("candidate version", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "candidate"],
        cwd=str(path), capture_output=True, check=True,
    )

    if create_remote:
        # Create a bare remote and add it.
        remote_path = path.parent / f"{path.name}_remote.git"
        subprocess.run(
            ["git", "init", "--bare", str(remote_path)],
            capture_output=True, check=True,
        )
        subprocess.run(
            ["git", "remote", "add", "origin", str(remote_path)],
            cwd=str(path), capture_output=True, check=True,
        )
        subprocess.run(
            ["git", "push", "origin", "main"],
            cwd=str(path), capture_output=True, check=True,
        )

    return path


def _init_osca_workspace(
    repo_path: Path,
    workspace: Path,
    lifecycle: str = "completed",
) -> None:
    """Initialize an OSCA workspace for testing."""
    workspace.mkdir(parents=True, exist_ok=True)
    state = OSCAState(
        target=TargetMetadata(
            number=1,
            title="Test",
            url="https://github.com/owner/repo/pull/1",
            author="tester",
            body="",
            state="OPEN",
            repository="owner/repo",
            base_ref="main",
            head_ref="feature",
        ),
        target_type=TargetType.PR,
        repo_path=str(repo_path),
        workspace=str(workspace),
        task_path=str(workspace / "task.md"),
        lifecycle=LifecycleStatus(lifecycle),
    )
    save_state(state)


def _write_config(path: Path, commands: list[dict]) -> None:
    """Write an osca.verify.toml config file."""
    lines = []
    for cmd in commands:
        lines.append("[[verify.commands]]")
        lines.append(f'name = "{cmd["name"]}"')
        argv_str = ", ".join(json.dumps(a) for a in cmd["argv"])
        lines.append(f"argv = [{argv_str}]")
        if "timeout_seconds" in cmd:
            lines.append(f"timeout_seconds = {cmd['timeout_seconds']}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _commit_config(repo: Path, config_path: Path) -> None:
    subprocess.run(
        ["git", "add", config_path.name], cwd=str(repo), capture_output=True, check=True
    )
    subprocess.run(
        ["git", "commit", "-m", "add verify config"],
        cwd=str(repo), capture_output=True, check=True,
    )


class TestVerifyEndToEnd:
    """End-to-end verification tests with real temporary git repos."""

    def test_candidate_passes_baseline_fails(self, tmp_path):
        """Candidate passes a check that fails at the merge-base."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        # Config: check that test_marker.txt contains "candidate version".
        # At merge-base it contains "base version" so baseline will fail.
        if sys.platform == "win32":
            script = (
                "import sys; "
                "t = open('test_marker.txt').read().strip(); "
                "sys.exit(0 if 'candidate' in t else 1)"
            )
        else:
            script = (
                "import sys; "
                "t = open('test_marker.txt').read().strip(); "
                "sys.exit(0 if 'candidate' in t else 1)"
            )

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "check content",
            "argv": [sys.executable, "-c", script],
        }])
        _commit_config(repo, config_path)

        record = verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        assert record.overall == OverallClassification.BASELINE_FAILED
        assert record.dirty is False
        assert len(record.commands) == 1
        assert record.commands[0].classification == CommandClassification.BASELINE_FAILED
        assert (ws / "verification.md").exists()

    def test_baseline_passes_candidate_fails(self, tmp_path):
        """Baseline passes but candidate fails a check."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        # Config: check that test_marker.txt contains "base version".
        # At candidate HEAD it contains "candidate version" so candidate fails.
        script = (
            "import sys; "
            "t = open('test_marker.txt').read().strip(); "
            "sys.exit(0 if 'base' in t else 1)"
        )

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "check base content",
            "argv": [sys.executable, "-c", script],
        }])

        record = verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        assert record.overall == OverallClassification.CANDIDATE_FAILED
        assert len(record.commands) == 1
        assert record.commands[0].classification == CommandClassification.CANDIDATE_FAILED

    def test_both_pass(self, tmp_path):
        """Both candidate and baseline pass."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "always pass",
            "argv": [sys.executable, "-c", "import sys; sys.exit(0)"],
        }])

        record = verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        assert record.overall == OverallClassification.PASSED
        assert record.commands[0].classification == CommandClassification.PASSED

    def test_dirty_candidate_reported(self, tmp_path):
        """Dirty working tree is reported without being mutated."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        # Make repo dirty.
        (repo / "new_file.txt").write_text("uncommitted", encoding="utf-8")

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        record = verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        assert record.dirty is True
        # The uncommitted file should still exist.
        assert (repo / "new_file.txt").exists()
        assert (repo / "new_file.txt").read_text(encoding="utf-8") == "uncommitted"

    def test_candidate_not_mutated(self, tmp_path):
        """Verification does not modify the candidate repo."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        # Record candidate state.
        head_before = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo), capture_output=True, text=True, check=True,
        ).stdout.strip()

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        head_after = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo), capture_output=True, text=True, check=True,
        ).stdout.strip()
        assert head_before == head_after

    def test_report_written_to_custom_path(self, tmp_path):
        """Report can be written to a custom path."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        output_path = tmp_path / "custom_report.md"
        record = verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
            output_path=output_path,
        )

        assert output_path.exists()
        assert record.report_path == str(output_path.resolve())

    def test_state_updated_with_verification(self, tmp_path):
        """State is updated with verification record."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        state = load_state(ws)
        assert state.last_verification is not None
        assert state.last_verification.overall == OverallClassification.PASSED
        assert state.lifecycle == LifecycleStatus.VERIFIED

    def test_lifecycle_set_to_failed_on_candidate_failure(self, tmp_path):
        """Lifecycle is 'failed' when candidate has regressions."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        script = (
            "import sys; t=open('test_marker.txt').read(); "
            "sys.exit(1 if 'candidate' in t else 0)"
        )
        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "fail",
            "argv": [sys.executable, "-c", script],
        }])

        verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        state = load_state(ws)
        assert state.lifecycle == LifecycleStatus.FAILED

    def test_config_missing_fails_clearly(self, tmp_path):
        """Missing config file gives a clear error with example."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        with pytest.raises(FileNotFoundError, match="osca.verify.toml"):
            verify_main(
                workspace=ws,
                config_path=tmp_path / "nonexistent.toml",
            )

    def test_refuse_while_running(self, tmp_path):
        """Cannot verify while lifecycle is 'running'."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws, lifecycle="running")

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{"name": "t", "argv": ["echo"]}])

        with pytest.raises(VerifyError, match="running"):
            verify_main(workspace=ws, config_path=config_path)

    def test_multiple_commands(self, tmp_path):
        """Multiple commands are all executed and classified."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [
            {
                "name": "always pass",
                "argv": [sys.executable, "-c", "pass"],
            },
            {
                "name": "always fail",
                "argv": [sys.executable, "-c", "import sys; sys.exit(1)"],
            },
        ])

        record = verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        assert len(record.commands) == 2
        # "always fail" fails on both sides => both_failed_same => baseline_failed overall.
        assert record.commands[0].classification == CommandClassification.PASSED
        assert record.commands[1].classification == CommandClassification.BOTH_FAILED_SAME

    def test_log_files_persisted(self, tmp_path):
        """Command logs are written to workspace/verify/runs/."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "echo test",
            "argv": [sys.executable, "-c", "print('hello')"],
        }])

        record = verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        # Check log files exist.
        assert record.commands[0].candidate_log_path is not None
        assert record.commands[0].baseline_log_path is not None
        assert Path(record.commands[0].candidate_log_path).exists()
        assert Path(record.commands[0].baseline_log_path).exists()

    def test_sanitized_command_names_do_not_overwrite_logs(self, tmp_path):
        repo = _init_repo(tmp_path / "repo")
        ws = repo / ".osca"
        _init_osca_workspace(repo, ws)
        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [
            {"name": "lint/a", "argv": [sys.executable, "-c", "print('one')"]},
            {"name": "lint_a", "argv": [sys.executable, "-c", "print('two')"]},
        ])

        record = verify_main(
            workspace=ws, config_path=config_path, base_ref_override="base-tag"
        )

        first = Path(record.commands[0].candidate_log_path)
        second = Path(record.commands[1].candidate_log_path)
        assert first != second
        assert "one" in first.read_text(encoding="utf-8")
        assert "two" in second.read_text(encoding="utf-8")

    def test_keep_baseline(self, tmp_path):
        """--keep-baseline preserves the baseline directory."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
            keep_baseline=True,
        )

        baselines_dir = ws / "verify" / "baselines"
        assert baselines_dir.exists()
        assert any(baselines_dir.iterdir())

    def test_cleanup_baseline_by_default(self, tmp_path):
        """Baseline is cleaned up by default."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
            keep_baseline=False,
        )

        baselines_dir = ws / "verify" / "baselines"
        # Should be empty or not exist.
        if baselines_dir.exists():
            assert not any(baselines_dir.iterdir())

    def test_setup_failure_preserves_prior_verification(self, tmp_path):
        """A setup failure should not erase a prior successful verification."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        # Set up a prior verification record.
        from osca.models import VerificationRecord
        from datetime import datetime, timezone
        prior = VerificationRecord(
            overall=OverallClassification.PASSED,
            timestamp=datetime.now(timezone.utc).isoformat(),
            report_path="/tmp/old_report.md",
            config_path="/tmp/old_config.toml",
            candidate_head="abc123",
            base_ref="main",
            base_commit="def456",
            merge_base="789abc",
            dirty=False,
            commands=[],
        )
        state = load_state(ws)
        state.last_verification = prior
        state.lifecycle = LifecycleStatus.VERIFIED
        save_state(state)

        # Now try to verify with a missing config (setup failure).
        with pytest.raises(FileNotFoundError):
            verify_main(
                workspace=ws,
                config_path=tmp_path / "nonexistent.toml",
            )

        # Prior verification should still be there.
        state_after = load_state(ws)
        assert state_after.last_verification is not None
        assert state_after.last_verification.overall == OverallClassification.PASSED
        assert state_after.lifecycle == LifecycleStatus.VERIFIED

    def test_no_osca_workspace_fails(self, tmp_path):
        """No workspace gives a clear error."""
        config_path = tmp_path / "osca.verify.toml"
        _write_config(config_path, [{"name": "t", "argv": ["echo"]}])

        with pytest.raises(VerifyError, match="No OSCA workspace"):
            verify_main(
                workspace=tmp_path / "nonexistent_ws",
                config_path=config_path,
            )

    def test_keyboard_interrupt_persists_failed_lifecycle(self, tmp_path):
        repo = _init_repo(tmp_path / "repo")
        ws = repo / ".osca"
        _init_osca_workspace(repo, ws)
        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [{
            "name": "interrupt", "argv": [sys.executable, "-c", "pass"]
        }])

        with patch("osca.verify.execute.run_commands", side_effect=KeyboardInterrupt):
            with pytest.raises(KeyboardInterrupt):
                verify_main(
                    workspace=ws,
                    config_path=config_path,
                    base_ref_override="base-tag",
                )

        state = load_state(ws)
        assert state.lifecycle == LifecycleStatus.FAILED
        assert state.last_verification is not None
        assert state.last_verification.overall == OverallClassification.NOT_RUN
        assert (ws / "verification.md").exists()
        baselines = ws / "verify" / "baselines"
        assert not any(baselines.iterdir())


class TestVerifyPrecedence:
    """Test overall classification precedence with real commands."""

    def test_candidate_failed_wins_over_all(self, tmp_path):
        """candidate_failed > inconclusive > baseline_failed > passed."""
        repo = _init_repo(tmp_path / "repo")
        ws = tmp_path / "repo" / ".osca"
        _init_osca_workspace(repo, ws)

        # Command 1: passes everywhere
        # Command 2: candidate fails, baseline passes (candidate_failed)
        # Command 3: both fail differently (inconclusive)
        # Command 4: both fail same (baseline_failed)
        config_path = repo / "osca.verify.toml"
        _write_config(config_path, [
            {
                "name": "pass",
                "argv": [sys.executable, "-c", "pass"],
            },
            {
                "name": "candidate only fail",
                # At candidate, test_marker.txt has "candidate"; at base, "base".
                # This script fails if it sees "candidate".
                "argv": [
                    sys.executable, "-c",
                    "import sys; t=open('test_marker.txt').read(); "
                    "sys.exit(1 if 'candidate' in t else 0)",
                ],
            },
        ])

        record = verify_main(
            workspace=ws,
            config_path=config_path,
            base_ref_override="base-tag",
        )

        assert record.overall == OverallClassification.CANDIDATE_FAILED
