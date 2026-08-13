"""Run orchestration: lifecycle management, log persistence."""

from __future__ import annotations

import os
import hashlib
import sys
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from osca.agents import get as get_agent
from osca.models import (
    AgentResult,
    AgentStatus,
    ExecutionMode,
    LifecycleStatus,
    OSCAState,
    RunRecord,
)
from osca.state import load_state, save_state, update_lifecycle


def _git_worktree_fingerprint(repo_path: Path) -> str | None:
    """Hash tracked diffs and untracked contents without changing the repo."""
    try:
        diff = subprocess.run(
            ["git", "diff", "--binary", "HEAD", "--"],
            cwd=str(repo_path),
            capture_output=True,
            timeout=15,
        )
        untracked = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "-z"],
            cwd=str(repo_path),
            capture_output=True,
            timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if diff.returncode != 0 or untracked.returncode != 0:
        return None

    digest = hashlib.sha256(diff.stdout)
    for raw_name in sorted(filter(None, untracked.stdout.split(b"\0"))):
        digest.update(b"\0")
        digest.update(raw_name)
        try:
            digest.update((repo_path / os.fsdecode(raw_name)).read_bytes())
        except (OSError, ValueError):
            digest.update(b"<unreadable>")
    return digest.hexdigest()


def _runs_dir(workspace: str | Path) -> Path:
    """Return the runs/ directory inside a workspace, creating it if needed."""
    d = Path(workspace) / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _timestamp_slug() -> str:
    """Return a filesystem-safe timestamp string."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def persist_run_logs(
    workspace: str | Path,
    result: AgentResult,
    prefix: str = "",
) -> tuple[Optional[str], Optional[str]]:
    """Write stdout/stderr to timestamped files under <workspace>/runs/.

    The optional *prefix* is prepended to the filename (e.g. "plan_")
    so that plan and implementation logs never collide.

    Returns (stdout_path, stderr_path).
    """
    runs = _runs_dir(workspace)
    ts = _timestamp_slug()

    stdout_file = runs / f"{prefix}{ts}_stdout.txt"
    stderr_file = runs / f"{prefix}{ts}_stderr.txt"
    stdout_file.write_text(result.stdout, encoding="utf-8")
    stderr_file.write_text(result.stderr, encoding="utf-8")
    stdout_path: Optional[str] = str(stdout_file.resolve())
    stderr_path: Optional[str] = str(stderr_file.resolve())

    return stdout_path, stderr_path


def build_run_record(
    result: AgentResult,
    stdout_path: Optional[str],
    stderr_path: Optional[str],
) -> RunRecord:
    """Convert an AgentResult into a RunRecord for state persistence."""
    return RunRecord(
        agent_name=result.agent_name,
        status=result.status,
        exit_code=result.exit_code,
        started_at=result.started_at,
        completed_at=result.completed_at,
        duration_seconds=result.duration_seconds,
        stdout_file=stdout_path,
        stderr_file=stderr_path,
        changed_files=result.changed_files,
        command_description=result.command_description,
    )


def execute_plan(
    workspace: str | Path,
    agent_name: str = "claude",
    dry_run: bool = False,
    timeout: Optional[int] = None,
    force: bool = False,
) -> AgentResult:
    """Execute a planning agent within an OSCA workspace.

    1. Load and validate state and task.md existence.
    2. Refuse if lifecycle is 'running'.
    3. Refuse to overwrite an existing non-empty plan.md unless *force*.
    4. Transition lifecycle to 'running'.
    5. Invoke the agent adapter in PLAN mode.
    6. On success: write stdout to plan.md atomically, persist plan logs,
       set lifecycle to 'planned', record selected_agent, plan_path, last_plan.
    7. On failure: persist plan logs and last_plan, set lifecycle to 'failed'.
       Do NOT create or overwrite plan.md.

    Returns the AgentResult.
    """
    ws = Path(workspace)
    state = load_state(ws)

    task_path = Path(state.task_path)
    if not task_path.exists():
        raise FileNotFoundError(
            f"Task file not found: {task_path}. Run 'osca start' first."
        )

    # Refuse while running.
    if state.lifecycle == LifecycleStatus.RUNNING:
        raise RuntimeError(
            "Cannot plan while lifecycle is 'running'. "
            "Wait for the current run to finish or reset the workspace."
        )

    # Overwrite protection for plan.md.
    plan_path = ws / "plan.md"
    if (
        plan_path.exists()
        and plan_path.read_text(encoding="utf-8").strip()
        and not force
    ):
        raise RuntimeError(
            f"Plan file already exists: {plan_path}. "
            "Use --force to overwrite."
        )

    task_prompt = task_path.read_text(encoding="utf-8")

    adapter_cls = get_agent(agent_name)
    adapter = adapter_cls()
    repo_path = Path(state.repo_path)
    fingerprint_before = (
        _git_worktree_fingerprint(repo_path) if not dry_run else None
    )

    # Transition to running (unless dry_run).
    if not dry_run:
        state.lifecycle = LifecycleStatus.RUNNING
        state.selected_agent = agent_name
        save_state(state)

    try:
        result = adapter.run(
            task_prompt=task_prompt,
            repo_path=repo_path,
            dry_run=dry_run,
            timeout=timeout,
            mode=ExecutionMode.PLAN,
        )
    except KeyboardInterrupt:
        result = AgentResult(
            agent_name=agent_name,
            status=AgentStatus.FAILED,
            exit_code=None,
            started_at=datetime.now(timezone.utc).isoformat(),
            completed_at=datetime.now(timezone.utc).isoformat(),
            duration_seconds=0.0,
            stdout="",
            stderr="Interrupted by user (Ctrl+C)",
            changed_files=[],
            command_description="interrupted",
        )
        stdout_path, stderr_path = persist_run_logs(ws, result, prefix="plan_")
        record = build_run_record(result, stdout_path, stderr_path)
        state = load_state(ws)
        state.lifecycle = LifecycleStatus.FAILED
        state.last_plan = record
        save_state(state)
        raise
    except Exception as exc:
        result = AgentResult(
            agent_name=agent_name,
            status=AgentStatus.FAILED,
            exit_code=None,
            started_at=datetime.now(timezone.utc).isoformat(),
            completed_at=datetime.now(timezone.utc).isoformat(),
            duration_seconds=0.0,
            stdout="",
            stderr=f"Agent adapter error: {type(exc).__name__}: {exc}",
            changed_files=[],
            command_description="adapter error",
        )

    if not dry_run and result.status == AgentStatus.COMPLETED:
        fingerprint_after = _git_worktree_fingerprint(repo_path)
        if (
            fingerprint_before is not None
            and fingerprint_after is not None
            and fingerprint_after != fingerprint_before
        ):
            result.status = AgentStatus.FAILED
            result.exit_code = None
            message = (
                "Read-only planning changed repository contents; plan rejected."
            )
            result.stderr = (
                f"{result.stderr.rstrip()}\n{message}"
                if result.stderr
                else message
            )

    if dry_run:
        # Dry run is a pure preview: no lifecycle or log mutations.
        print(f"Agent:   {result.agent_name}")
        print(f"Mode:    plan")
        print(f"Repo:    {repo_path}")
        print(f"Command: {result.command_description}")
        print("Prompt:")
        print(task_prompt)
        return result

    stdout_path, stderr_path = persist_run_logs(ws, result, prefix="plan_")
    record = build_run_record(result, stdout_path, stderr_path)

    if result.status == AgentStatus.COMPLETED and result.stdout.strip():
        # Success: write plan.md atomically.
        fd, tmp_path = tempfile.mkstemp(
            suffix=".tmp",
            prefix=".plan_",
            dir=str(ws),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(result.stdout)
            os.replace(tmp_path, str(plan_path))
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

        state = load_state(ws)
        state.lifecycle = LifecycleStatus.PLANNED
        state.selected_agent = agent_name
        state.plan_path = str(plan_path.resolve())
        state.last_plan = record
        save_state(state)
    else:
        # Failure: do not create/overwrite plan.md.
        state = load_state(ws)
        state.lifecycle = LifecycleStatus.FAILED
        state.last_plan = record
        save_state(state)

    return result


def execute_run(
    workspace: str | Path,
    agent_name: str = "claude",
    dry_run: bool = False,
    timeout: Optional[int] = None,
) -> AgentResult:
    """Execute an agent run within an OSCA workspace.

    1. Load and validate state and task.md existence.
    2. Validate that a non-empty plan.md exists.
    3. Transition lifecycle to 'running'.
    4. Invoke the agent adapter.
    5. Persist logs and update state with the result.
    6. Transition lifecycle to 'completed' or 'failed'.

    Returns the AgentResult.
    Raises FileNotFoundError if state or task.md is missing.
    Raises ValueError if state is invalid.
    Raises RuntimeError if plan.md is missing or empty.
    """
    ws = Path(workspace)
    state = load_state(ws)

    task_path = Path(state.task_path)
    if not task_path.exists():
        raise FileNotFoundError(
            f"Task file not found: {task_path}. Run 'osca start' first."
        )

    if state.lifecycle == LifecycleStatus.RUNNING:
        raise RuntimeError(
            "Cannot run while lifecycle is 'running'. "
            "Wait for the current operation to finish."
        )

    # Require a non-empty plan.md.
    plan_path = ws / "plan.md"
    if (
        not plan_path.exists()
        or not plan_path.read_text(encoding="utf-8").strip()
    ):
        raise RuntimeError(
            "No implementation plan found. Run 'osca plan' first, then review "
            "and edit plan.md before running the agent."
        )

    task_prompt = task_path.read_text(encoding="utf-8")
    plan_prompt = plan_path.read_text(encoding="utf-8")
    combined_prompt = task_prompt + "\n\n## Implementation Plan\n\n" + plan_prompt

    adapter_cls = get_agent(agent_name)
    adapter = adapter_cls()
    repo_path = Path(state.repo_path)

    # Transition to running (unless dry_run, which doesn't mutate lifecycle
    # as if work completed -- but we do record it started for visibility).
    if not dry_run:
        state.lifecycle = LifecycleStatus.RUNNING
        state.selected_agent = agent_name
        save_state(state)

    try:
        result = adapter.run(
            task_prompt=combined_prompt,
            repo_path=repo_path,
            dry_run=dry_run,
            timeout=timeout,
            mode=ExecutionMode.IMPLEMENT,
        )
    except KeyboardInterrupt:
        # Persist interrupted state cleanly.
        result = AgentResult(
            agent_name=agent_name,
            status=AgentStatus.FAILED,
            exit_code=None,
            started_at=datetime.now(timezone.utc).isoformat(),
            completed_at=datetime.now(timezone.utc).isoformat(),
            duration_seconds=0.0,
            stdout="",
            stderr="Interrupted by user (Ctrl+C)",
            changed_files=[],
            command_description="interrupted",
        )
        stdout_path, stderr_path = persist_run_logs(ws, result)
        record = build_run_record(result, stdout_path, stderr_path)
        state = load_state(ws)
        state.lifecycle = LifecycleStatus.FAILED
        state.last_run = record
        save_state(state)
        raise
    except Exception as exc:
        result = AgentResult(
            agent_name=agent_name,
            status=AgentStatus.FAILED,
            exit_code=None,
            started_at=datetime.now(timezone.utc).isoformat(),
            completed_at=datetime.now(timezone.utc).isoformat(),
            duration_seconds=0.0,
            stdout="",
            stderr=f"Agent adapter error: {type(exc).__name__}: {exc}",
            changed_files=[],
            command_description="adapter error",
        )

    if dry_run:
        # Dry run is a pure preview: no lifecycle or log mutations.
        print(f"Agent:   {result.agent_name}")
        print(f"Mode:    implement")
        print(f"Repo:    {repo_path}")
        print(f"Command: {result.command_description}")
        print("Prompt:")
        print(combined_prompt)
        return result

    stdout_path, stderr_path = persist_run_logs(ws, result)
    record = build_run_record(result, stdout_path, stderr_path)
    lifecycle = (
        LifecycleStatus.COMPLETED
        if result.status == AgentStatus.COMPLETED
        else LifecycleStatus.FAILED
    )
    update_lifecycle(ws, lifecycle, last_run=record)

    return result
