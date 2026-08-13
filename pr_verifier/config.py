"""TOML configuration loading for validation plans."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CommandConfig:
    """A single validation command to run."""

    name: str
    command: str
    timeout_seconds: int = 600


@dataclass
class RepoConfig:
    """Repository-related configuration."""

    workdir: str = ".worktrees"


@dataclass
class VerifierConfig:
    """Top-level verifier configuration loaded from TOML."""

    repo: RepoConfig = field(default_factory=RepoConfig)
    commands: list[CommandConfig] = field(default_factory=list)


def load_config(path: str | Path) -> VerifierConfig:
    """Load a verifier configuration from a TOML file.

    Raises FileNotFoundError if the file does not exist.
    Raises tomllib.TOMLDecodeError if the file is not valid TOML.
    """
    path = Path(path)
    with open(path, "rb") as f:
        data = tomllib.load(f)

    repo_data = data.get("repo", {})
    repo = RepoConfig(workdir=repo_data.get("workdir", ".worktrees"))

    commands = []
    for cmd_data in data.get("commands", []):
        commands.append(CommandConfig(
            name=cmd_data.get("name", "unnamed"),
            command=cmd_data.get("command", ""),
            timeout_seconds=cmd_data.get("timeout_seconds", 600),
        ))

    return VerifierConfig(repo=repo, commands=commands)


def default_config() -> VerifierConfig:
    """Return a default no-op configuration."""
    return VerifierConfig()
