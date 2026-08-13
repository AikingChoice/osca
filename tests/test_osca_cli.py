"""Tests for OSCA CLI commands (start, status, run)."""

import json
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from osca.cli import main, _build_parser, _cmd_start, _cmd_status, _cmd_run
from osca.models import (
    AgentStatus,
    LifecycleStatus,
    OSCAState,
    RunRecord,
    TargetMetadata,
    TargetType,
)
from osca.state import save_state


def _sample_metadata() -> TargetMetadata:
    return TargetMetadata(
        number=42,
        title="Test Issue",
        url="https://github.com/owner/repo/issues/42",
        author="tester",
        body="Fix this",
        state="OPEN",
        repository="owner/repo",
    )


def _init_workspace(tmp_path, lifecycle=LifecycleStatus.READY, with_plan=True) -> tuple[str, str]:
    """Create a repo dir with .git and an initialized workspace.

    When *with_plan* is True (the default), a minimal plan.md is also written
    so that ``osca run`` does not reject the workspace.
    """
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    ws = repo / ".osca"
    ws.mkdir()

    state = OSCAState(
        target=_sample_metadata(),
        target_type=TargetType.ISSUE,
        repo_path=str(repo),
        workspace=str(ws),
        task_path=str(ws / "task.md"),
        lifecycle=lifecycle,
    )
    save_state(state)

    # Write a minimal task.md
    (ws / "task.md").write_text("# Task\n", encoding="utf-8")

    if with_plan:
        (ws / "plan.md").write_text("## Plan\n\nDo stuff.", encoding="utf-8")

    return str(repo), str(ws)


class TestBuildParser:
    """Test argument parser construction."""

    def test_has_start_command(self):
        parser = _build_parser()
        args = parser.parse_args([
            "start", "https://github.com/o/r/issues/1", "--repo", "/tmp/r",
        ])
        assert args.command == "start"
        assert args.url == "https://github.com/o/r/issues/1"
        assert args.repo == "/tmp/r"

    def test_has_status_command(self):
        parser = _build_parser()
        args = parser.parse_args(["status", "--workspace", "/tmp/ws"])
        assert args.command == "status"

    def test_has_run_command(self):
        parser = _build_parser()
        args = parser.parse_args(["run", "--workspace", "/tmp/ws"])
        assert args.command == "run"
        assert args.agent == "claude"

    def test_run_dry_run_flag(self):
        parser = _build_parser()
        args = parser.parse_args(["run", "--workspace", "/tmp/ws", "--dry-run"])
        assert args.dry_run is True

    def test_run_timeout(self):
        parser = _build_parser()
        args = parser.parse_args(["run", "--workspace", "/tmp/ws", "--timeout", "300"])
        assert args.timeout == 300

    def test_start_force_flag(self):
        parser = _build_parser()
        args = parser.parse_args([
            "start", "https://github.com/o/r/issues/1",
            "--repo", "/tmp/r", "--force",
        ])
        assert args.force is True


class TestCmdStart:
    """Test the start command."""

    def test_start_issue(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        ws = tmp_path / "custom_ws"

        with patch("osca.github._gh_available", return_value=False):
            rc = main([
                "start", "https://github.com/owner/repo/issues/42",
                "--repo", str(repo),
                "--workspace", str(ws),
            ])

        assert rc == 0
        assert (ws / "state.json").exists()
        assert (ws / "task.md").exists()

    def test_start_pr(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        ws = tmp_path / "ws"

        with patch("osca.github._gh_available", return_value=False):
            rc = main([
                "start", "https://github.com/owner/repo/pull/100",
                "--repo", str(repo),
                "--workspace", str(ws),
            ])

        assert rc == 0
        state_data = json.loads((ws / "state.json").read_text(encoding="utf-8"))
        assert state_data["target_type"] == "pull_request"

    def test_start_default_workspace(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)

        with patch("osca.github._gh_available", return_value=False):
            rc = main([
                "start", "https://github.com/owner/repo/issues/1",
                "--repo", str(repo),
            ])

        assert rc == 0
        assert (repo / ".osca" / "state.json").exists()

    def test_start_rejects_non_git_repo(self, tmp_path):
        repo = tmp_path / "not_a_repo"
        repo.mkdir()

        rc = main([
            "start", "https://github.com/owner/repo/issues/1",
            "--repo", str(repo),
        ])
        assert rc == 1

    def test_start_rejects_invalid_url(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)

        rc = main([
            "start", "https://example.com/not-github",
            "--repo", str(repo),
        ])
        assert rc == 1

    def test_start_refuses_overwrite_without_force(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)

        with patch("osca.github._gh_available", return_value=False):
            main([
                "start", "https://github.com/owner/repo/issues/1",
                "--repo", str(repo),
            ])
            rc = main([
                "start", "https://github.com/owner/repo/issues/2",
                "--repo", str(repo),
            ])

        assert rc == 1

    def test_start_force_overwrites(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)

        with patch("osca.github._gh_available", return_value=False):
            main([
                "start", "https://github.com/owner/repo/issues/1",
                "--repo", str(repo),
            ])
            rc = main([
                "start", "https://github.com/owner/repo/issues/99",
                "--repo", str(repo), "--force",
            ])

        assert rc == 0
        ws = repo / ".osca"
        state_data = json.loads((ws / "state.json").read_text(encoding="utf-8"))
        assert state_data["target"]["number"] == 99


class TestCmdStatus:
    """Test the status command."""

    def test_status_shows_target(self, tmp_path):
        _, ws = _init_workspace(tmp_path)
        rc = main(["status", "--workspace", ws])
        assert rc == 0

    def test_status_no_workspace_fails(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        rc = main(["status"])
        assert rc == 1

    def test_status_no_state_fails(self, tmp_path):
        rc = main(["status", "--workspace", str(tmp_path / "empty")])
        assert rc == 1

    def test_status_invalid_state_fails(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "state.json").write_text("not json", encoding="utf-8")
        rc = main(["status", "--workspace", str(ws)])
        assert rc == 1

    def test_status_shells_last_run(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        ws = repo / ".osca"
        ws.mkdir()

        state = OSCAState(
            target=_sample_metadata(),
            target_type=TargetType.ISSUE,
            repo_path=str(repo),
            workspace=str(ws),
            task_path=str(ws / "task.md"),
            lifecycle=LifecycleStatus.COMPLETED,
            last_run=RunRecord(
                agent_name="claude",
                status=AgentStatus.COMPLETED,
                exit_code=0,
                started_at="2025-01-01T00:00:00Z",
                completed_at="2025-01-01T00:01:00Z",
                duration_seconds=60.0,
                stdout_file=str(ws / "runs" / "stdout.txt"),
                stderr_file=None,
            ),
        )
        save_state(state)

        rc = main(["status", "--workspace", str(ws)])
        assert rc == 0


class TestCmdRun:
    """Test the run command."""

    def test_run_no_workspace_fails(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        rc = main(["run"])
        assert rc == 1

    def test_status_discovers_workspace_from_cwd(self, tmp_path, monkeypatch):
        repo, _ = _init_workspace(tmp_path)
        monkeypatch.chdir(repo)
        assert main(["status"]) == 0

    def test_dry_run_discovers_workspace_and_prints_prompt(
        self, tmp_path, monkeypatch, capsys
    ):
        repo, _ = _init_workspace(tmp_path)
        monkeypatch.chdir(repo)
        assert main(["run", "--dry-run"]) == 0
        output = capsys.readouterr().out
        assert "Prompt:" in output
        assert "# Task" in output

    def test_run_no_state_fails(self, tmp_path):
        rc = main(["run", "--workspace", str(tmp_path / "empty")])
        assert rc == 1

    def test_run_no_task_md_fails(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        ws = repo / ".osca"
        ws.mkdir()

        state = OSCAState(
            target=_sample_metadata(),
            target_type=TargetType.ISSUE,
            repo_path=str(repo),
            workspace=str(ws),
            task_path=str(ws / "task.md"),
            lifecycle=LifecycleStatus.READY,
        )
        save_state(state)
        # Don't create task.md

        rc = main(["run", "--workspace", str(ws)])
        assert rc == 1

    def test_dry_run_does_not_mutate_lifecycle(self, tmp_path):
        repo, ws = _init_workspace(tmp_path)

        with patch("osca.agents.claude._find_claude_executable", return_value="/usr/bin/claude"):
            rc = main(["run", "--workspace", ws, "--dry-run"])

        assert rc == 0
        # Lifecycle should still be READY.
        from osca.state import load_state
        state = load_state(ws)
        assert state.lifecycle == LifecycleStatus.READY
        assert not (Path(ws) / "runs").exists()

    def test_run_successful(self, tmp_path, monkeypatch):
        repo, ws = _init_workspace(tmp_path)
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/usr/bin/claude")

        mock_proc = MagicMock(returncode=0, stdout="Done!", stderr="")
        with patch("subprocess.run", return_value=mock_proc):
            with patch("osca.agents.claude._git_changed_files", return_value=["a.py"]):
                rc = main(["run", "--workspace", ws])

        assert rc == 0
        from osca.state import load_state
        state = load_state(ws)
        assert state.lifecycle == LifecycleStatus.COMPLETED
        assert state.last_run is not None
        assert state.last_run.status == AgentStatus.COMPLETED

    def test_run_failed_agent(self, tmp_path, monkeypatch):
        repo, ws = _init_workspace(tmp_path)
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/usr/bin/claude")

        mock_proc = MagicMock(returncode=1, stdout="", stderr="Error!")
        with patch("subprocess.run", return_value=mock_proc):
            with patch("osca.agents.claude._git_changed_files", return_value=[]):
                rc = main(["run", "--workspace", ws])

        assert rc == 1
        from osca.state import load_state
        state = load_state(ws)
        assert state.lifecycle == LifecycleStatus.FAILED

    def test_run_timeout(self, tmp_path, monkeypatch):
        repo, ws = _init_workspace(tmp_path)
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/usr/bin/claude")

        import subprocess
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("claude", 5)):
            with patch("osca.agents.claude._git_changed_files", return_value=[]):
                rc = main(["run", "--workspace", ws, "--timeout", "5"])

        assert rc == 1

    def test_run_missing_executable(self, tmp_path, monkeypatch):
        repo, ws = _init_workspace(tmp_path)
        monkeypatch.delenv("OSCA_CLAUDE_COMMAND", raising=False)
        monkeypatch.setattr("shutil.which", lambda name: None)
        monkeypatch.setattr("pathlib.Path.is_file", lambda self: False)

        rc = main(["run", "--workspace", ws])
        assert rc == 1

    def test_run_unknown_agent_is_clear_failure(self, tmp_path, capsys):
        _, ws = _init_workspace(tmp_path)
        rc = main(["run", "--workspace", ws, "--agent", "missing"])
        assert rc == 1
        assert "Unknown agent adapter" in capsys.readouterr().err

    def test_run_rejects_nonpositive_timeout(self, tmp_path, capsys):
        _, ws = _init_workspace(tmp_path)
        assert main(["run", "--workspace", ws, "--timeout", "0"]) == 1
        assert "greater than zero" in capsys.readouterr().err

    def test_unexpected_adapter_error_persists_failed_state(
        self, tmp_path, monkeypatch
    ):
        _, ws = _init_workspace(tmp_path)

        class ExplodingAdapter:
            def run(self, **kwargs):
                raise RuntimeError("unexpected failure")

        monkeypatch.setattr(
            "osca.orchestrator.get_agent", lambda name: ExplodingAdapter
        )
        assert main(["run", "--workspace", ws]) == 1

        from osca.state import load_state
        state = load_state(ws)
        assert state.lifecycle == LifecycleStatus.FAILED
        assert state.last_run is not None
        assert "unexpected failure" in Path(
            state.last_run.stderr_file
        ).read_text(encoding="utf-8")

    def test_run_persists_logs(self, tmp_path, monkeypatch):
        repo, ws = _init_workspace(tmp_path)
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/usr/bin/claude")

        mock_proc = MagicMock(
            returncode=0,
            stdout="output line 1\noutput line 2",
            stderr="warning line",
        )
        with patch("subprocess.run", return_value=mock_proc):
            with patch("osca.agents.claude._git_changed_files", return_value=[]):
                main(["run", "--workspace", ws])

        runs_dir = Path(ws) / "runs"
        assert runs_dir.exists()
        stdout_files = list(runs_dir.glob("*_stdout.txt"))
        stderr_files = list(runs_dir.glob("*_stderr.txt"))
        assert len(stdout_files) >= 1
        assert len(stderr_files) >= 1

    def test_run_persists_empty_logs(self, tmp_path, monkeypatch):
        _, ws = _init_workspace(tmp_path)
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/usr/bin/claude")
        mock_proc = MagicMock(returncode=0, stdout="", stderr="")
        with patch("subprocess.run", return_value=mock_proc):
            with patch("osca.agents.claude._git_changed_files", return_value=[]):
                assert main(["run", "--workspace", ws]) == 0

        from osca.state import load_state
        state = load_state(ws)
        assert state.last_run is not None
        assert Path(state.last_run.stdout_file).exists()
        assert Path(state.last_run.stderr_file).exists()


class TestMainEntryPoint:
    """Test the main() entry point."""

    def test_no_command_shows_help(self):
        rc = main([])
        assert rc == 0

    def test_unknown_command(self):
        rc = main(["bogus"])
        assert rc != 0
