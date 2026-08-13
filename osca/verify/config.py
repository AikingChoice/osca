"""TOML configuration loading for OSCA verification.

Config format::

    [verify]
    base_ref = "upstream/main"  # optional

    [[verify.commands]]
    name = "unit tests"
    argv = ["python", "-m", "pytest", "-q"]
    timeout_seconds = 600
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class VerifyCommandConfig:
    """A single verification command to run."""

    name: str
    argv: list[str]
    timeout_seconds: int = 600


@dataclass
class VerifyConfig:
    """Top-level verification configuration loaded from TOML."""

    base_ref: str = ""
    commands: list[VerifyCommandConfig] = field(default_factory=list)


EXAMPLE_TOML = """\
[verify]
# base_ref = "upstream/main"  # optional; CLI --base wins

[[verify.commands]]
name = "unit tests"
argv = ["python", "-m", "pytest", "-q"]
timeout_seconds = 600
"""


def load_verify_config(path: str | Path) -> VerifyConfig:
    """Load a verification configuration from a TOML file.

    Raises FileNotFoundError with a helpful example if the file does not exist.
    Raises ValueError on validation failures.
    Raises tomllib.TOMLDecodeError if the file is not valid TOML.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"Config file not found: {path}\n\n"
            "Create an osca.verify.toml in your repository root. Example:\n\n"
            f"{EXAMPLE_TOML}"
        )

    with open(path, "rb") as f:
        data = tomllib.load(f)

    # Reject unknown top-level keys.
    allowed_top = {"verify"}
    unknown_top = set(data) - allowed_top
    if unknown_top:
        raise ValueError(
            f"Unknown top-level keys in config: {', '.join(sorted(unknown_top))}"
        )

    verify_data = data.get("verify")
    if verify_data is None:
        raise ValueError(
            "Config must contain a [verify] section.\n\n"
            f"Example:\n{EXAMPLE_TOML}"
        )

    if not isinstance(verify_data, dict):
        raise ValueError("[verify] must be a table")

    # Reject unknown keys in [verify].
    allowed_verify = {"base_ref", "commands"}
    unknown_verify = set(verify_data) - allowed_verify
    if unknown_verify:
        raise ValueError(
            f"Unknown keys in [verify]: {', '.join(sorted(unknown_verify))}"
        )

    base_ref = verify_data.get("base_ref", "")
    if not isinstance(base_ref, str):
        raise ValueError("base_ref must be a string")

    raw_commands = verify_data.get("commands")
    if raw_commands is None:
        raise ValueError(
            "Config must contain at least one [[verify.commands]] entry.\n\n"
            f"Example:\n{EXAMPLE_TOML}"
        )

    if not isinstance(raw_commands, list):
        raise ValueError("[[verify.commands]] must be a list")

    if len(raw_commands) == 0:
        raise ValueError(
            "Config must contain at least one [[verify.commands]] entry.\n\n"
            f"Example:\n{EXAMPLE_TOML}"
        )

    # Reject unknown keys in each command.
    allowed_cmd_keys = {"name", "argv", "timeout_seconds"}
    commands: list[VerifyCommandConfig] = []
    seen_names: set[str] = set()

    for i, raw_cmd in enumerate(raw_commands):
        if not isinstance(raw_cmd, dict):
            raise ValueError(f"[[verify.commands]] entry {i} must be a table")

        unknown_cmd = set(raw_cmd) - allowed_cmd_keys
        if unknown_cmd:
            raise ValueError(
                f"Unknown keys in [[verify.commands]] entry {i}: "
                f"{', '.join(sorted(unknown_cmd))}"
            )

        name = raw_cmd.get("name")
        if not name or not isinstance(name, str) or not name.strip():
            raise ValueError(
                f"[[verify.commands]] entry {i}: 'name' must be a non-empty string"
            )
        name = name.strip()

        if name in seen_names:
            raise ValueError(
                f"[[verify.commands]] entry {i}: duplicate command name '{name}'"
            )
        seen_names.add(name)

        argv = raw_cmd.get("argv")
        if not argv or not isinstance(argv, list):
            raise ValueError(
                f"[[verify.commands]] entry {i} ('{name}'): "
                "'argv' must be a non-empty list of strings"
            )
        if not all(isinstance(s, str) and s.strip() for s in argv):
            raise ValueError(
                f"[[verify.commands]] entry {i} ('{name}'): "
                "'argv' entries must be non-empty strings"
            )

        timeout = raw_cmd.get("timeout_seconds", 600)
        if not isinstance(timeout, int) or timeout <= 0:
            raise ValueError(
                f"[[verify.commands]] entry {i} ('{name}'): "
                "'timeout_seconds' must be a positive integer"
            )

        commands.append(VerifyCommandConfig(
            name=name,
            argv=argv,
            timeout_seconds=timeout,
        ))

    return VerifyConfig(base_ref=base_ref, commands=commands)
