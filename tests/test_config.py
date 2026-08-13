"""Tests for TOML configuration loading."""

import tempfile
from pathlib import Path

import pytest

from pr_verifier.config import load_config, default_config, VerifierConfig, CommandConfig, RepoConfig


class TestLoadConfig:
    """Test TOML config loading."""

    def test_load_full_config(self, tmp_path):
        config_file = tmp_path / "verifier.toml"
        config_file.write_text("""
[repo]
workdir = ".worktrees"

[[commands]]
name = "unit tests"
command = "python -m pytest"
timeout_seconds = 600

[[commands]]
name = "lint"
command = "ruff check ."
timeout_seconds = 120
""")

        config = load_config(config_file)

        assert config.repo.workdir == ".worktrees"
        assert len(config.commands) == 2
        assert config.commands[0].name == "unit tests"
        assert config.commands[0].command == "python -m pytest"
        assert config.commands[0].timeout_seconds == 600
        assert config.commands[1].name == "lint"
        assert config.commands[1].command == "ruff check ."
        assert config.commands[1].timeout_seconds == 120

    def test_load_minimal_config(self, tmp_path):
        config_file = tmp_path / "minimal.toml"
        config_file.write_text("")

        config = load_config(config_file)

        assert config.repo.workdir == ".worktrees"
        assert config.commands == []

    def test_load_config_with_defaults(self, tmp_path):
        config_file = tmp_path / "defaults.toml"
        config_file.write_text("""
[[commands]]
name = "test"
command = "echo hello"
""")

        config = load_config(config_file)

        assert config.commands[0].timeout_seconds == 600

    def test_file_not_found(self):
        with pytest.raises(FileNotFoundError):
            load_config("/nonexistent/path/config.toml")

    def test_invalid_toml(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("this is not valid toml [[[")

        with pytest.raises(Exception):  # tomllib.TOMLDecodeError
            load_config(config_file)


class TestDefaultConfig:
    """Test default config generation."""

    def test_default_config(self):
        config = default_config()

        assert config.repo.workdir == ".worktrees"
        assert config.commands == []
        assert isinstance(config, VerifierConfig)

    def test_default_config_is_noop(self):
        config = default_config()

        assert len(config.commands) == 0
