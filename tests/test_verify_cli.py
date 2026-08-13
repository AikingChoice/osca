"""Tests for verify CLI integration."""

import subprocess
import sys
import json
from pathlib import Path

import pytest

from osca.cli import main, _build_parser
from osca.models import (
    CommandClassification,
    LifecycleStatus,
    OverallClassification,
    OSCAState,
    TargetMetadata,
    TargetType,
    VerificationRecord,
    CommandSummary,
)
from osca.state import load_state, save_state
from datetime import datetime, timezone


def _init_repo(path: Path) -> Path:
    """Create a git repo with two commits."""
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
    (path / "file.txt").write_text("base", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "base"],
        cwd=str(path), capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "tag", "base-tag"],
        cwd=str(path), capture_output=True, check=True,
    )
    (path / "file.txt").write_text("candidate", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(path), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "candidate"],
        cwd=str(path), capture_output=True, check=True,
    )
    return path


def _init_workspace(repo: Path) -> str:
    """Initialize OSCA workspace."""
    ws = repo / ".osca"
    ws.mkdir(parents=True, exist_ok=True)
    state = OSCAState(
        target=TargetMetadata(
            number=1, title="Test", url="https://github.com/o/r/pull/1",
            author="t", body="", state="OPEN", repository="o/r",
            base_ref="main", head_ref="feat",
        ),
        target_type=TargetType.PR,
        repo_path=str(repo),
        workspace=str(ws),
        task_path=str(ws / "task.md"),
        lifecycle=LifecycleStatus.COMPLETED,
    )
    save_state(state)
    return str(ws)


def _write_config(repo: Path, commands: list[dict]) -> str:
    """Write config and return path."""
    config_path = repo / "osca.verify.toml"
    lines = []
    for cmd in commands:
        lines.append("[[verify.commands]]")
        lines.append(f'name = "{cmd["name"]}"')
        argv_str = ", ".join(json.dumps(a) for a in cmd["argv"])
        lines.append(f"argv = [{argv_str}]")
        lines.append("")
    config_path.write_text("\n".join(lines), encoding="utf-8")
    return str(config_path)


class TestVerifyParser:
    """Test verify argument parsing."""

    def test_verify_command(self):
        parser = _build_parser()
        args = parser.parse_args(["verify", "--config", "test.toml"])
        assert args.command == "verify"
        assert args.config == "test.toml"

    def test_verify_base_flag(self):
        parser = _build_parser()
        args = parser.parse_args(["verify", "--base", "origin/main"])
        assert args.base == "origin/main"

    def test_verify_output_flag(self):
        parser = _build_parser()
        args = parser.parse_args(["verify", "--output", "report.md"])
        assert args.output == "report.md"

    def test_verify_keep_baseline(self):
        parser = _build_parser()
        args = parser.parse_args(["verify", "--keep-baseline"])
        assert args.keep_baseline is True

    def test_verify_workspace_flag(self):
        parser = _build_parser()
        args = parser.parse_args(["verify", "--workspace", "/tmp/ws"])
        assert args.workspace == "/tmp/ws"


class TestVerifyCLI:
    """Test verify command via CLI main()."""

    def test_verify_success(self, tmp_path):
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)
        config = _write_config(repo, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        rc = main(["verify", "--workspace", ws, "--config", config, "--base", "base-tag"])
        assert rc == 0

    def test_verify_candidate_failure(self, tmp_path):
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)
        script = (
            "import sys; t=open('file.txt').read(); "
            "sys.exit(1 if 'candidate' in t else 0)"
        )
        config = _write_config(repo, [{
            "name": "fail",
            "argv": [sys.executable, "-c", script],
        }])

        rc = main(["verify", "--workspace", ws, "--config", config, "--base", "base-tag"])
        assert rc == 1

    def test_verify_missing_config(self, tmp_path, capsys):
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)

        rc = main(["verify", "--workspace", ws, "--config", str(tmp_path / "nope.toml")])
        assert rc == 1
        assert "not found" in capsys.readouterr().err.lower() or "osca.verify.toml" in capsys.readouterr().err

    def test_verify_shows_report_path(self, tmp_path, capsys):
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)
        config = _write_config(repo, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        main(["verify", "--workspace", ws, "--config", config, "--base", "base-tag"])
        output = capsys.readouterr().out
        assert "Report:" in output

    def test_verify_shows_command_counts(self, tmp_path, capsys):
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)
        config = _write_config(repo, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        main(["verify", "--workspace", ws, "--config", config, "--base", "base-tag"])
        output = capsys.readouterr().out
        assert "Commands:" in output

    def test_status_shows_verification(self, tmp_path, capsys):
        """status command shows last verification info."""
        repo = _init_repo(tmp_path / "repo")
        ws = repo / ".osca"
        ws.mkdir(parents=True, exist_ok=True)

        # Set up state with a verification record.
        state = OSCAState(
            target=TargetMetadata(
                number=1, title="Test", url="https://github.com/o/r/pull/1",
                author="t", body="", state="OPEN", repository="o/r",
            ),
            target_type=TargetType.PR,
            repo_path=str(repo),
            workspace=str(ws),
            task_path=str(ws / "task.md"),
            lifecycle=LifecycleStatus.VERIFIED,
            last_verification=VerificationRecord(
                overall=OverallClassification.PASSED,
                timestamp="2025-01-01T00:00:00+00:00",
                report_path=str(ws / "verification.md"),
                config_path=str(repo / "osca.verify.toml"),
                candidate_head="abc123def456789",
                base_ref="upstream/main",
                base_commit="def456abc123789",
                merge_base="789abc123def456",
                dirty=False,
                commands=[
                    CommandSummary(
                        name="test",
                        argv=["echo"],
                        classification=CommandClassification.PASSED,
                        candidate_exit_code=0,
                        candidate_duration=1.0,
                        baseline_exit_code=0,
                        baseline_duration=1.0,
                    ),
                ],
            ),
        )
        save_state(state)

        rc = main(["status", "--workspace", str(ws)])
        assert rc == 0
        output = capsys.readouterr().out
        assert "verified" in output
        assert "1/1 passed" in output

    def test_verify_default_config_path(self, tmp_path):
        """Verify uses <repo>/osca.verify.toml by default."""
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)
        # Write config at default location.
        _write_config(repo, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])

        # Don't pass --config; it should find osca.verify.toml in repo root.
        rc = main(["verify", "--workspace", ws, "--base", "base-tag"])
        assert rc == 0


class TestExitCodes:
    """Test CLI exit code behavior."""

    def test_exit_0_on_passed(self, tmp_path):
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)
        config = _write_config(repo, [{
            "name": "pass",
            "argv": [sys.executable, "-c", "pass"],
        }])
        assert main(["verify", "--workspace", ws, "--config", config, "--base", "base-tag"]) == 0

    def test_exit_0_on_baseline_failed(self, tmp_path):
        """baseline_failed returns 0 (not a candidate regression)."""
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)
        # Command that fails on both sides equally.
        config = _write_config(repo, [{
            "name": "both fail",
            "argv": [sys.executable, "-c", "import sys; sys.exit(1)"],
        }])
        assert main(["verify", "--workspace", ws, "--config", config, "--base", "base-tag"]) == 0

    def test_exit_1_on_candidate_failed(self, tmp_path):
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)
        # Script that fails only on candidate.
        script = (
            "import sys; t=open('file.txt').read(); "
            "sys.exit(1 if 'candidate' in t else 0)"
        )
        config = _write_config(repo, [{
            "name": "candidate fail",
            "argv": [sys.executable, "-c", script],
        }])
        assert main(["verify", "--workspace", ws, "--config", config, "--base", "base-tag"]) == 1

    def test_exit_1_on_config_error(self, tmp_path):
        repo = _init_repo(tmp_path / "repo")
        ws = _init_workspace(repo)
        assert main(["verify", "--workspace", ws, "--config", str(tmp_path / "nope.toml")]) == 1
