"""Tests for OSCA agent abstraction, Claude adapter, and registry."""

import os
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from osca.agents import register, get, available_agents, _REGISTRY
from osca.agents.base import AgentAdapter
from osca.agents.claude import (
    ClaudeAdapter,
    build_claude_command,
    _find_claude_executable,
)
from osca.models import AgentResult, AgentStatus, ExecutionMode


class TestAgentRegistry:
    """Test the adapter registry."""

    def test_claude_registered(self):
        assert "claude" in available_agents()

    def test_get_claude(self):
        cls = get("claude")
        assert cls is ClaudeAdapter

    def test_get_unknown_raises(self):
        with pytest.raises(KeyError, match="Unknown agent adapter"):
            get("nonexistent")

    def test_register_custom(self):
        class DummyAdapter(AgentAdapter):
            @property
            def name(self):
                return "dummy"

            def build_command(
                self, task_prompt, repo_path, dry_run=False, timeout=None,
                mode=ExecutionMode.IMPLEMENT,
            ):
                return ["dummy"]

            def run(
                self, task_prompt, repo_path, dry_run=False, timeout=None,
                mode=ExecutionMode.IMPLEMENT,
            ):
                return AgentResult(
                    agent_name="dummy", status=AgentStatus.DRY_RUN,
                )

        register("dummy", DummyAdapter)
        assert "dummy" in available_agents()
        assert get("dummy") is DummyAdapter

        # Clean up.
        del _REGISTRY["dummy"]


class TestClaudeAdapterInterface:
    """Test ClaudeAdapter implements the interface."""

    def test_name(self):
        adapter = ClaudeAdapter()
        assert adapter.name == "claude"

    def test_is_agent_adapter(self):
        adapter = ClaudeAdapter()
        assert isinstance(adapter, AgentAdapter)


class TestBuildClaudeCommand:
    """Test command construction (easy-to-test function)."""

    def test_basic_command(self):
        cmd = build_claude_command(
            "claude", "some prompt", Path("/tmp/repo"),
        )
        assert cmd[0] == "claude"
        assert "--print" in cmd
        assert "--permission-mode" in cmd
        assert "acceptEdits" in cmd
        assert "Bash(git commit *)" in cmd
        assert "Bash(git push *)" in cmd
        assert "Bash(gh pr create *)" in cmd
        # Prompt goes via stdin, not as argument.
        assert "some prompt" not in cmd

    def test_with_timeout(self):
        cmd = build_claude_command(
            "claude", "prompt", Path("/tmp/repo"), timeout=300,
        )
        assert "--timeout" not in cmd

    def test_plan_mode_is_read_only(self):
        cmd = build_claude_command(
            "claude", "prompt", Path("/tmp/repo"), mode=ExecutionMode.PLAN,
        )
        index = cmd.index("--permission-mode")
        assert cmd[index + 1] == "plan"

    def test_implement_mode_accepts_edits(self):
        cmd = build_claude_command(
            "claude", "prompt", Path("/tmp/repo"),
            mode=ExecutionMode.IMPLEMENT,
        )
        index = cmd.index("--permission-mode")
        assert cmd[index + 1] == "acceptEdits"

    def test_no_timeout_by_default(self):
        cmd = build_claude_command("claude", "prompt", Path("/tmp/repo"))
        assert "--timeout" not in cmd

    def test_custom_executable(self):
        cmd = build_claude_command(
            "/usr/local/bin/claude", "prompt", Path("/tmp/repo"),
        )
        assert cmd[0] == "/usr/local/bin/claude"

    def test_windows_fallback_executable(self):
        cmd = build_claude_command(
            r"D:\npm-global\claude.cmd", "prompt", Path("/tmp/repo"),
        )
        assert cmd[0] == r"D:\npm-global\claude.cmd"


class TestFindClaudeExecutable:
    """Test executable discovery."""

    def test_env_var_takes_precedence(self, monkeypatch):
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/custom/claude")
        assert _find_claude_executable() == "/custom/claude"

    def test_falls_back_to_which(self, monkeypatch):
        monkeypatch.delenv("OSCA_CLAUDE_COMMAND", raising=False)
        monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/claude" if name == "claude" else None)
        monkeypatch.setattr("pathlib.Path.is_file", lambda self: False)
        assert _find_claude_executable() == "/usr/bin/claude"

    def test_returns_none_when_not_found(self, monkeypatch):
        monkeypatch.delenv("OSCA_CLAUDE_COMMAND", raising=False)
        monkeypatch.setattr("shutil.which", lambda name: None)
        monkeypatch.setattr("pathlib.Path.is_file", lambda self: False)
        assert _find_claude_executable() is None


class TestClaudeAdapterDryRun:
    """Test that dry run does not execute."""

    def test_dry_run_returns_dry_run_status(self, tmp_path):
        adapter = ClaudeAdapter()
        result = adapter.run(
            task_prompt="test prompt",
            repo_path=tmp_path,
            dry_run=True,
        )

        assert result.status == AgentStatus.DRY_RUN
        assert result.exit_code is None
        assert result.agent_name == "claude"

    def test_dry_run_does_not_launch_process(self, tmp_path):
        adapter = ClaudeAdapter()
        with patch("subprocess.run") as mock_run:
            adapter.run(
                task_prompt="test prompt",
                repo_path=tmp_path,
                dry_run=True,
            )
        mock_run.assert_not_called()

    def test_dry_run_command_description(self, tmp_path):
        adapter = ClaudeAdapter()
        result = adapter.run(
            task_prompt="test",
            repo_path=tmp_path,
            dry_run=True,
        )
        assert "--print" in result.command_description
        assert "--permission-mode acceptEdits" in result.command_description


class TestClaudeAdapterExecution:
    """Test actual adapter execution (mocked subprocess)."""

    def test_successful_execution(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/usr/bin/claude")
        adapter = ClaudeAdapter()

        mock_proc = MagicMock(
            returncode=0,
            stdout="Done! Changed 2 files.",
            stderr="",
        )
        with patch("subprocess.run", return_value=mock_proc):
            with patch("osca.agents.claude._git_changed_files", return_value=["a.py"]):
                result = adapter.run(
                    task_prompt="fix the bug",
                    repo_path=tmp_path,
                    timeout=60,
                )

        assert result.status == AgentStatus.COMPLETED
        assert result.exit_code == 0
        assert result.stdout == "Done! Changed 2 files."
        assert result.changed_files == ["a.py"]
        assert result.duration_seconds >= 0

    def test_nonzero_exit_returns_failed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/usr/bin/claude")
        adapter = ClaudeAdapter()

        mock_proc = MagicMock(
            returncode=1,
            stdout="",
            stderr="Error: something went wrong",
        )
        with patch("subprocess.run", return_value=mock_proc):
            with patch("osca.agents.claude._git_changed_files", return_value=[]):
                result = adapter.run(
                    task_prompt="fix the bug",
                    repo_path=tmp_path,
                )

        assert result.status == AgentStatus.FAILED
        assert result.exit_code == 1

    def test_timeout_returns_failed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/usr/bin/claude")
        adapter = ClaudeAdapter()

        import subprocess
        timeout_error = subprocess.TimeoutExpired(
            "claude", 10, output=b"partial output", stderr=b"partial error"
        )
        with patch("subprocess.run", side_effect=timeout_error):
            with patch(
                "osca.agents.claude._git_changed_files",
                return_value=["changed.py"],
            ):
                result = adapter.run(
                    task_prompt="fix the bug",
                    repo_path=tmp_path,
                    timeout=10,
                )

        assert result.status == AgentStatus.FAILED
        assert "timed out" in result.stderr
        assert "partial error" in result.stderr
        assert result.stdout == "partial output"
        assert result.changed_files == ["changed.py"]

    def test_missing_executable_returns_failed(self, tmp_path, monkeypatch):
        monkeypatch.delenv("OSCA_CLAUDE_COMMAND", raising=False)
        monkeypatch.setattr("shutil.which", lambda name: None)
        monkeypatch.setattr("pathlib.Path.is_file", lambda self: False)

        adapter = ClaudeAdapter()
        result = adapter.run(
            task_prompt="fix the bug",
            repo_path=tmp_path,
        )

        assert result.status == AgentStatus.FAILED
        assert "not found" in result.stderr.lower()

    def test_command_not_run_with_shell_true(self, tmp_path, monkeypatch):
        """Verify shell=True is never used."""
        monkeypatch.setenv("OSCA_CLAUDE_COMMAND", "/usr/bin/claude")
        adapter = ClaudeAdapter()

        mock_proc = MagicMock(returncode=0, stdout="", stderr="")
        with patch("subprocess.run", return_value=mock_proc) as mock_run:
            with patch("osca.agents.claude._git_changed_files", return_value=[]):
                adapter.run(task_prompt="test", repo_path=tmp_path)

        call_kwargs = mock_run.call_args
        # Check that shell=True was NOT passed.
        if call_kwargs.kwargs:
            assert call_kwargs.kwargs.get("shell") is not True
        elif len(call_kwargs) > 1:
            assert call_kwargs[1].get("shell") is not True


class TestAgentResultModel:
    """Test AgentResult data model."""

    def test_minimal_result(self):
        result = AgentResult(agent_name="test", status=AgentStatus.DRY_RUN)
        assert result.agent_name == "test"
        assert result.exit_code is None
        assert result.changed_files == []

    def test_full_result(self):
        result = AgentResult(
            agent_name="claude",
            status=AgentStatus.COMPLETED,
            exit_code=0,
            started_at="2025-01-01T00:00:00Z",
            completed_at="2025-01-01T00:01:00Z",
            duration_seconds=60.0,
            stdout="output",
            stderr="",
            changed_files=["a.py"],
            command_description="claude --print",
        )
        assert result.duration_seconds == 60.0
        assert result.changed_files == ["a.py"]
