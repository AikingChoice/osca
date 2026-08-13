"""Planning-gate tests. These tests never launch a real coding agent."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from osca.cli import main
from osca.models import (
    AgentResult,
    AgentStatus,
    ExecutionMode,
    LifecycleStatus,
    OSCAState,
    TargetMetadata,
    TargetType,
)
from osca.orchestrator import execute_plan, execute_run
from osca.state import load_state, save_state


def _workspace(tmp_path: Path, lifecycle=LifecycleStatus.READY) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    workspace = repo / ".osca"
    workspace.mkdir()
    state = OSCAState(
        target=TargetMetadata(
            number=7,
            title="Add a focused feature",
            url="https://github.com/example/project/issues/7",
            author="contributor",
            body="Implement the requested behavior.",
            state="OPEN",
            repository="example/project",
        ),
        target_type=TargetType.ISSUE,
        repo_path=str(repo.resolve()),
        workspace=str(workspace.resolve()),
        task_path=str((workspace / "task.md").resolve()),
        lifecycle=lifecycle,
    )
    save_state(state)
    (workspace / "task.md").write_text("# Task\n\nDo the work.", encoding="utf-8")
    return repo, workspace


def _install_fake(
    monkeypatch,
    *,
    status=AgentStatus.COMPLETED,
    stdout="# Implementation Plan\n\n1. Change the parser.\n",
    stderr="",
):
    calls = []

    class FakeAdapter:
        def run(self, **kwargs):
            calls.append(kwargs)
            return AgentResult(
                agent_name="fake",
                status=status,
                exit_code=0 if status == AgentStatus.COMPLETED else 1,
                started_at="2026-01-01T00:00:00+00:00",
                completed_at="2026-01-01T00:00:01+00:00",
                duration_seconds=1.0,
                stdout=stdout,
                stderr=stderr,
                changed_files=[],
                command_description="fake-agent",
            )

    monkeypatch.setattr("osca.orchestrator.get_agent", lambda name: FakeAdapter)
    return calls


def test_plan_success_writes_exact_output_and_state(tmp_path, monkeypatch):
    _, workspace = _workspace(tmp_path)
    plan = "# Plan\n\n- Edit `module.py`.\n- Run tests.\n"
    calls = _install_fake(monkeypatch, stdout=plan)

    result = execute_plan(workspace, agent_name="fake")

    assert result.status == AgentStatus.COMPLETED
    assert (workspace / "plan.md").read_text(encoding="utf-8") == plan
    state = load_state(workspace)
    assert state.lifecycle == LifecycleStatus.PLANNED
    assert state.plan_path == str((workspace / "plan.md").resolve())
    assert state.last_plan is not None
    assert Path(state.last_plan.stdout_file).name.startswith("plan_")
    assert calls[0]["mode"] == ExecutionMode.PLAN


def test_plan_rejects_repository_mutation(tmp_path, monkeypatch):
    _, workspace = _workspace(tmp_path)
    _install_fake(monkeypatch)
    fingerprints = iter(["before", "after"])
    monkeypatch.setattr(
        "osca.orchestrator._git_worktree_fingerprint",
        lambda repo: next(fingerprints),
    )

    result = execute_plan(workspace, agent_name="fake")

    assert result.status == AgentStatus.FAILED
    assert not (workspace / "plan.md").exists()
    assert "changed repository contents" in result.stderr
    assert load_state(workspace).lifecycle == LifecycleStatus.FAILED


@pytest.mark.parametrize(
    ("status", "stdout"),
    [(AgentStatus.FAILED, "new but failed"), (AgentStatus.COMPLETED, "  \n")],
)
def test_failed_or_blank_plan_preserves_existing_plan(
    tmp_path, monkeypatch, status, stdout
):
    _, workspace = _workspace(tmp_path)
    plan_path = workspace / "plan.md"
    plan_path.write_text("user reviewed plan", encoding="utf-8")
    _install_fake(monkeypatch, status=status, stdout=stdout, stderr="failure")

    result = execute_plan(workspace, agent_name="fake", force=True)

    assert result.status == status
    assert plan_path.read_text(encoding="utf-8") == "user reviewed plan"
    state = load_state(workspace)
    assert state.lifecycle == LifecycleStatus.FAILED
    assert state.last_plan is not None


def test_plan_refuses_overwrite_without_force(tmp_path, monkeypatch):
    _, workspace = _workspace(tmp_path)
    (workspace / "plan.md").write_text("keep me", encoding="utf-8")
    _install_fake(monkeypatch)

    with pytest.raises(RuntimeError, match="already exists"):
        execute_plan(workspace, agent_name="fake")


def test_plan_dry_run_has_no_mutations(tmp_path, monkeypatch):
    _, workspace = _workspace(tmp_path)
    calls = _install_fake(monkeypatch, status=AgentStatus.DRY_RUN, stdout="")
    before = (workspace / "state.json").read_text(encoding="utf-8")

    result = execute_plan(workspace, agent_name="fake", dry_run=True)

    assert result.status == AgentStatus.DRY_RUN
    assert calls[0]["mode"] == ExecutionMode.PLAN
    assert (workspace / "state.json").read_text(encoding="utf-8") == before
    assert not (workspace / "plan.md").exists()
    assert not (workspace / "runs").exists()


@pytest.mark.parametrize("content", [None, "", "  \n\t"])
def test_run_rejects_missing_or_blank_plan(tmp_path, content):
    _, workspace = _workspace(tmp_path)
    if content is not None:
        (workspace / "plan.md").write_text(content, encoding="utf-8")

    with pytest.raises(RuntimeError, match="No implementation plan"):
        execute_run(workspace, agent_name="fake", dry_run=True)


def test_run_uses_user_edited_plan_and_implement_mode(tmp_path, monkeypatch):
    _, workspace = _workspace(tmp_path, lifecycle=LifecycleStatus.PLANNED)
    edited_plan = "# Reviewed Plan\n\nOnly change `safe.py`."
    (workspace / "plan.md").write_text(edited_plan, encoding="utf-8")
    calls = _install_fake(monkeypatch, stdout="implemented")

    result = execute_run(workspace, agent_name="fake")

    assert result.status == AgentStatus.COMPLETED
    assert calls[0]["mode"] == ExecutionMode.IMPLEMENT
    assert "# Task" in calls[0]["task_prompt"]
    assert edited_plan in calls[0]["task_prompt"]
    state = load_state(workspace)
    assert state.lifecycle == LifecycleStatus.COMPLETED
    assert state.last_run is not None
    assert not Path(state.last_run.stdout_file).name.startswith("plan_")


@pytest.mark.parametrize("operation", ["plan", "run"])
def test_running_state_blocks_new_operations(tmp_path, monkeypatch, operation):
    _, workspace = _workspace(tmp_path, lifecycle=LifecycleStatus.RUNNING)
    (workspace / "plan.md").write_text("valid plan", encoding="utf-8")
    _install_fake(monkeypatch)

    with pytest.raises(RuntimeError, match="lifecycle is 'running'"):
        if operation == "plan":
            execute_plan(workspace, agent_name="fake", force=True)
        else:
            execute_run(workspace, agent_name="fake")


def test_old_phase_one_state_loads_without_plan_fields(tmp_path):
    _, workspace = _workspace(tmp_path)
    data = json.loads((workspace / "state.json").read_text(encoding="utf-8"))
    data.pop("plan_path", None)
    data.pop("last_plan", None)
    (workspace / "state.json").write_text(json.dumps(data), encoding="utf-8")

    state = load_state(workspace)

    assert state.plan_path is None
    assert state.last_plan is None


def test_start_force_removes_stale_plan(tmp_path, monkeypatch):
    repo, workspace = _workspace(tmp_path)
    (workspace / "plan.md").write_text("stale plan", encoding="utf-8")
    for name in ("review.md", "review-plan.md", "verification.md"):
        (workspace / name).write_text("stale", encoding="utf-8")
    monkeypatch.setattr("osca.cli.fetch_metadata", lambda url: load_state(workspace).target)

    rc = main([
        "start",
        "https://github.com/example/project/issues/8",
        "--repo",
        str(repo),
        "--force",
    ])

    assert rc == 0
    assert not (workspace / "plan.md").exists()
    assert not (workspace / "review.md").exists()
    assert not (workspace / "review-plan.md").exists()
    assert not (workspace / "verification.md").exists()
    assert load_state(workspace).plan_path is None


def test_status_shows_plan_information(tmp_path, monkeypatch, capsys):
    _, workspace = _workspace(tmp_path)
    _install_fake(monkeypatch)
    execute_plan(workspace, agent_name="fake")

    assert main(["status", "--workspace", str(workspace)]) == 0
    output = capsys.readouterr().out
    assert "Status:    planned" in output
    assert "Plan file:" in output
    assert "Last plan:" in output


def test_plan_cli_validates_timeout(tmp_path, capsys):
    _, workspace = _workspace(tmp_path)
    rc = main(["plan", "--workspace", str(workspace), "--timeout", "0"])
    assert rc == 1
    assert "greater than zero" in capsys.readouterr().err
