"""Command execution for verification: sequential, shell=False, with timeout."""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

from osca.verify.config import VerifyCommandConfig


class CommandStatus(str, Enum):
    """Result status of a single command execution."""

    PASSED = "passed"
    FAILED = "failed"
    TIMEOUT = "timeout"


@dataclass
class CommandResult:
    """Result of running a single verification command."""

    name: str
    argv: list[str]
    status: CommandStatus
    exit_code: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    timed_out: bool = False


def run_command(
    cmd: VerifyCommandConfig,
    cwd: str | Path,
) -> CommandResult:
    """Execute a single command with shell=False and timeout.

    Captures stdout/stderr. On timeout, partial output is preserved.
    """
    start = time.monotonic()
    try:
        result = subprocess.run(
            cmd.argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=cmd.timeout_seconds,
            cwd=str(cwd),
        )
        elapsed = time.monotonic() - start
        status = CommandStatus.PASSED if result.returncode == 0 else CommandStatus.FAILED
        return CommandResult(
            name=cmd.name,
            argv=cmd.argv,
            status=status,
            exit_code=result.returncode,
            stdout=result.stdout or "",
            stderr=result.stderr or "",
            duration_seconds=elapsed,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - start
        # Extract partial output safely.
        stdout = ""
        stderr = ""
        if exc.stdout is not None:
            if isinstance(exc.stdout, bytes):
                stdout = exc.stdout.decode("utf-8", errors="replace")
            else:
                stdout = exc.stdout
        if exc.stderr is not None:
            if isinstance(exc.stderr, bytes):
                stderr = exc.stderr.decode("utf-8", errors="replace")
            else:
                stderr = exc.stderr
        return CommandResult(
            name=cmd.name,
            argv=cmd.argv,
            status=CommandStatus.TIMEOUT,
            exit_code=None,
            stdout=stdout,
            stderr=stderr + f"\nTimed out after {cmd.timeout_seconds}s",
            duration_seconds=elapsed,
            timed_out=True,
        )
    except OSError as exc:
        elapsed = time.monotonic() - start
        return CommandResult(
            name=cmd.name,
            argv=cmd.argv,
            status=CommandStatus.FAILED,
            exit_code=None,
            stderr=f"Could not start command: {exc}",
            duration_seconds=elapsed,
        )


def run_commands(
    commands: list[VerifyCommandConfig],
    cwd: str | Path,
) -> list[CommandResult]:
    """Run commands sequentially, continuing after failure.

    Returns a list of CommandResult, one per command.
    """
    results: list[CommandResult] = []
    for cmd in commands:
        results.append(run_command(cmd, cwd))
    return results
