"""Command execution for base and candidate checkouts."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from enum import Enum

from pr_verifier.config import CommandConfig


class CommandStatus(str, Enum):
    """Result status of a command execution."""

    PASSED = "passed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    SKIPPED = "skipped"


@dataclass
class CommandResult:
    """Result of running a single command."""

    name: str
    command: str
    status: CommandStatus
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0


@dataclass
class RunSummary:
    """Summary of all command results for one checkout (base or candidate)."""

    results: list[CommandResult] = field(default_factory=list)

    @property
    def all_passed(self) -> bool:
        return all(r.status == CommandStatus.PASSED for r in self.results) if self.results else True

    @property
    def any_failed(self) -> bool:
        return any(r.status in (CommandStatus.FAILED, CommandStatus.TIMEOUT) for r in self.results)

    @property
    def passed_count(self) -> int:
        return sum(1 for r in self.results if r.status == CommandStatus.PASSED)

    @property
    def failed_count(self) -> int:
        return sum(1 for r in self.results if r.status in (CommandStatus.FAILED, CommandStatus.TIMEOUT))


def run_command(cmd: CommandConfig, cwd: str | None = None) -> CommandResult:
    """Execute a single command with timeout.

    This MVP runs commands in the current directory.
    Future versions will support worktree-based execution.
    """
    import time

    start = time.monotonic()
    try:
        result = subprocess.run(
            cmd.command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=cmd.timeout_seconds,
            cwd=cwd,
        )
        elapsed = time.monotonic() - start
        status = CommandStatus.PASSED if result.returncode == 0 else CommandStatus.FAILED
        return CommandResult(
            name=cmd.name,
            command=cmd.command,
            status=status,
            exit_code=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            duration_seconds=elapsed,
        )
    except subprocess.TimeoutExpired:
        elapsed = time.monotonic() - start
        return CommandResult(
            name=cmd.name,
            command=cmd.command,
            status=CommandStatus.TIMEOUT,
            exit_code=None,
            stdout="",
            stderr=f"Timed out after {cmd.timeout_seconds}s",
            duration_seconds=elapsed,
        )


def run_commands(
    commands: list[CommandConfig],
    cwd: str | None = None,
) -> RunSummary:
    """Run a list of commands and return a summary.

    For MVP, commands are run sequentially.
    """
    results = []
    for cmd in commands:
        if not cmd.command.strip():
            results.append(CommandResult(
                name=cmd.name,
                command=cmd.command,
                status=CommandStatus.SKIPPED,
            ))
            continue
        results.append(run_command(cmd, cwd=cwd))
    return RunSummary(results=results)


def run_validation_plan(
    commands: list[CommandConfig],
    base_cwd: str | None = None,
    candidate_cwd: str | None = None,
) -> tuple[RunSummary, RunSummary]:
    """Run the same commands against both base and candidate.

    For MVP, if worktree paths are not provided, commands are skipped
    and marked as not_run in the report.

    Returns (base_summary, candidate_summary).
    """
    if base_cwd is None and candidate_cwd is None:
        # No worktrees available, so skip all commands.
        skipped = [CommandResult(
            name=cmd.name,
            command=cmd.command,
            status=CommandStatus.SKIPPED,
        ) for cmd in commands if cmd.command.strip()]
        empty = RunSummary(results=skipped)
        return empty, empty

    base_summary = run_commands(commands, cwd=base_cwd)
    candidate_summary = run_commands(commands, cwd=candidate_cwd)
    return base_summary, candidate_summary
