"""Abstract base for coding-agent adapters."""

from __future__ import annotations

import abc
from pathlib import Path
from typing import Optional

from osca.models import AgentResult, ExecutionMode


class AgentAdapter(abc.ABC):
    """Protocol for a coding agent that receives a task and produces a result.

    Subclasses must implement `name`, `build_command`, and `run`.

    The ``mode`` parameter distinguishes plan (read-only inspection) from
    implement (code-editing) execution.  Adapters that do not support plan
    mode should raise ``ValueError``.
    """

    @property
    @abc.abstractmethod
    def name(self) -> str:
        """Short identifier for this adapter (e.g. 'claude')."""
        ...

    @abc.abstractmethod
    def build_command(
        self,
        task_prompt: str,
        repo_path: Path,
        dry_run: bool = False,
        timeout: Optional[int] = None,
        mode: ExecutionMode = ExecutionMode.IMPLEMENT,
    ) -> list[str]:
        """Build the command-line invocation (no shell=True).

        Returns the argv list. Called by `run` but also available for
        inspection in dry-run mode.
        """
        ...

    @abc.abstractmethod
    def run(
        self,
        task_prompt: str,
        repo_path: Path,
        dry_run: bool = False,
        timeout: Optional[int] = None,
        mode: ExecutionMode = ExecutionMode.IMPLEMENT,
    ) -> AgentResult:
        """Execute the agent against a task prompt.

        - `task_prompt`: the full prompt to send (typically task.md content
          plus an execution contract).
        - `repo_path`: the local repository to use as cwd.
        - `dry_run`: if True, report what *would* run without executing.
        - `timeout`: seconds before the agent process is killed.
        - `mode`: plan (read-only) or implement (code-editing).

        Returns an AgentResult with captured output and status.
        """
        ...
