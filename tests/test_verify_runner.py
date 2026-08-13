"""Tests for verify command execution: shell=False, timeout, continue-on-fail."""

import subprocess
import sys
from pathlib import Path

import pytest

from osca.verify.config import VerifyCommandConfig
from osca.verify.runner import CommandResult, CommandStatus, run_command, run_commands


class TestRunCommand:
    """Test single command execution."""

    def test_successful_command(self, tmp_path):
        cmd = VerifyCommandConfig(name="test", argv=["echo", "hello"])
        result = run_command(cmd, cwd=tmp_path)
        assert result.status == CommandStatus.PASSED
        assert result.exit_code == 0
        assert "hello" in result.stdout
        assert result.duration_seconds >= 0

    def test_failing_command(self, tmp_path):
        if sys.platform == "win32":
            cmd = VerifyCommandConfig(name="fail", argv=["cmd", "/c", "exit", "1"])
        else:
            cmd = VerifyCommandConfig(name="fail", argv=["sh", "-c", "exit 1"])
        result = run_command(cmd, cwd=tmp_path)
        assert result.status == CommandStatus.FAILED
        assert result.exit_code == 1

    def test_command_with_stderr(self, tmp_path):
        if sys.platform == "win32":
            cmd = VerifyCommandConfig(
                name="stderr",
                argv=["cmd", "/c", "echo", "err", ">&2"],
            )
        else:
            cmd = VerifyCommandConfig(
                name="stderr",
                argv=["sh", "-c", "echo err >&2"],
            )
        result = run_command(cmd, cwd=tmp_path)
        assert "err" in result.stderr

    def test_command_uses_cwd(self, tmp_path):
        subdir = tmp_path / "sub"
        subdir.mkdir()
        (subdir / "marker.txt").write_text("found", encoding="utf-8")

        if sys.platform == "win32":
            cmd = VerifyCommandConfig(
                name="ls", argv=["cmd", "/c", "type", "marker.txt"]
            )
        else:
            cmd = VerifyCommandConfig(name="cat", argv=["cat", "marker.txt"])
        result = run_command(cmd, cwd=subdir)
        assert result.status == CommandStatus.PASSED
        assert "found" in result.stdout

    def test_timeout(self, tmp_path):
        cmd = VerifyCommandConfig(
            name="slow",
            argv=[sys.executable, "-c", "import time; time.sleep(10)"],
            timeout_seconds=1,
        )
        result = run_command(cmd, cwd=tmp_path)
        assert result.status == CommandStatus.TIMEOUT
        assert result.timed_out is True
        assert result.exit_code is None

    def test_timeout_preserves_partial_output(self, tmp_path):
        # Write a script that outputs something then hangs.
        script = tmp_path / "slow.py"
        script.write_text(
            "import sys; sys.stdout.write('partial'); "
            "sys.stdout.flush(); import time; time.sleep(60)",
            encoding="utf-8",
        )
        cmd = VerifyCommandConfig(
            name="slow",
            argv=[sys.executable, str(script)],
            timeout_seconds=2,
        )
        result = run_command(cmd, cwd=tmp_path)
        assert result.status == CommandStatus.TIMEOUT
        assert "partial" in result.stdout

    def test_shell_false_is_used(self, tmp_path):
        """Verify that commands are not run through a shell."""
        # A shell would expand *, but shell=False should not.
        if sys.platform == "win32":
            cmd = VerifyCommandConfig(name="echo", argv=["cmd", "/c", "echo", "*"])
        else:
            cmd = VerifyCommandConfig(name="echo", argv=["echo", "*"])
        result = run_command(cmd, cwd=tmp_path)
        assert result.status == CommandStatus.PASSED
        # With shell=False on Unix, * is literal.
        if sys.platform != "win32":
            assert "*" in result.stdout

    def test_argv_execution(self, tmp_path):
        """Test that argv list is used directly."""
        cmd = VerifyCommandConfig(
            name="multi",
            argv=[sys.executable, "-c", "print('from argv')"],
        )
        result = run_command(cmd, cwd=tmp_path)
        assert result.status == CommandStatus.PASSED
        assert "from argv" in result.stdout

    def test_missing_executable_is_a_failed_result(self, tmp_path):
        cmd = VerifyCommandConfig(
            name="missing", argv=["osca-command-that-does-not-exist-9f7d"]
        )
        result = run_command(cmd, cwd=tmp_path)
        assert result.status == CommandStatus.FAILED
        assert result.exit_code is None
        assert "Could not start command" in result.stderr


class TestRunCommands:
    """Test sequential command execution with continue-on-fail."""

    def test_all_pass(self, tmp_path):
        cmds = [
            VerifyCommandConfig(name="a", argv=["echo", "a"]),
            VerifyCommandConfig(name="b", argv=["echo", "b"]),
        ]
        results = run_commands(cmds, cwd=tmp_path)
        assert len(results) == 2
        assert all(r.status == CommandStatus.PASSED for r in results)

    def test_continues_after_failure(self, tmp_path):
        if sys.platform == "win32":
            cmds = [
                VerifyCommandConfig(name="fail", argv=["cmd", "/c", "exit", "1"]),
                VerifyCommandConfig(name="pass", argv=["echo", "ok"]),
            ]
        else:
            cmds = [
                VerifyCommandConfig(name="fail", argv=["sh", "-c", "exit 1"]),
                VerifyCommandConfig(name="pass", argv=["echo", "ok"]),
            ]
        results = run_commands(cmds, cwd=tmp_path)
        assert len(results) == 2
        assert results[0].status == CommandStatus.FAILED
        assert results[1].status == CommandStatus.PASSED

    def test_empty_commands(self, tmp_path):
        results = run_commands([], cwd=tmp_path)
        assert results == []
