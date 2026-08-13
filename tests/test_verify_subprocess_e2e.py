"""Black-box verification test through the installed module CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from osca.models import LifecycleStatus, OSCAState, TargetMetadata, TargetType
from osca.state import save_state


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def test_verify_cli_candidate_regression_black_box(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "OSCA Test")

    marker = repo / "marker.txt"
    marker.write_text("base", encoding="utf-8")
    _git(repo, "add", "marker.txt")
    _git(repo, "commit", "-m", "base")
    _git(repo, "tag", "base-tag")

    marker.write_text("candidate", encoding="utf-8")
    script = (
        "import sys; value=open('marker.txt').read(); "
        "sys.exit(1 if value == 'candidate' else 0)"
    )
    config = repo / "osca.verify.toml"
    config.write_text(
        "[[verify.commands]]\n"
        "name = \"candidate regression\"\n"
        f"argv = {json.dumps([sys.executable, '-c', script])}\n"
        "timeout_seconds = 30\n",
        encoding="utf-8",
    )
    _git(repo, "add", "marker.txt", "osca.verify.toml")
    _git(repo, "commit", "-m", "candidate")

    workspace = repo / ".osca"
    save_state(OSCAState(
        target=TargetMetadata(
            number=895,
            title="Black-box verification",
            url="https://github.com/owner/repo/pull/895",
            author="tester",
            body="",
            state="OPEN",
            repository="owner/repo",
            base_ref="main",
            head_ref="feature",
        ),
        target_type=TargetType.PR,
        repo_path=str(repo),
        workspace=str(workspace),
        task_path=str(workspace / "task.md"),
        lifecycle=LifecycleStatus.COMPLETED,
    ))

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "osca",
            "verify",
            "--workspace",
            str(workspace),
            "--config",
            str(config),
            "--base",
            "base-tag",
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "Verification: candidate_failed" in result.stdout

    state = json.loads((workspace / "state.json").read_text(encoding="utf-8"))
    assert state["lifecycle"] == "failed"
    assert state["last_verification"]["overall"] == "candidate_failed"
    summary = state["last_verification"]["commands"][0]
    assert summary["candidate_status"] == "failed"
    assert summary["baseline_status"] == "passed"

    report = (workspace / "verification.md").read_text(encoding="utf-8")
    assert "Candidate Failed" in report
    assert "candidate_failed" in report
    assert "owner/repo" in report
    assert (workspace / "verify" / "runs").exists()

    baselines = workspace / "verify" / "baselines"
    assert not baselines.exists() or not any(baselines.iterdir())
