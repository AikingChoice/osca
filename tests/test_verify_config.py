"""Tests for verify config loading and validation."""

import pytest

from osca.verify.config import load_verify_config, VerifyConfig, EXAMPLE_TOML


class TestLoadVerifyConfig:
    """Test TOML config loading with strict validation."""

    def test_valid_config(self, tmp_path):
        config_file = tmp_path / "osca.verify.toml"
        config_file.write_text("""
[verify]
base_ref = "upstream/main"

[[verify.commands]]
name = "unit tests"
argv = ["python", "-m", "pytest", "-q"]
timeout_seconds = 600

[[verify.commands]]
name = "lint"
argv = ["ruff", "check", "."]
timeout_seconds = 120
""")
        config = load_verify_config(config_file)
        assert config.base_ref == "upstream/main"
        assert len(config.commands) == 2
        assert config.commands[0].name == "unit tests"
        assert config.commands[0].argv == ["python", "-m", "pytest", "-q"]
        assert config.commands[0].timeout_seconds == 600
        assert config.commands[1].name == "lint"
        assert config.commands[1].argv == ["ruff", "check", "."]
        assert config.commands[1].timeout_seconds == 120

    def test_minimal_valid_config(self, tmp_path):
        config_file = tmp_path / "osca.verify.toml"
        config_file.write_text("""
[[verify.commands]]
name = "test"
argv = ["echo", "hello"]
""")
        config = load_verify_config(config_file)
        assert config.base_ref == ""
        assert len(config.commands) == 1
        assert config.commands[0].timeout_seconds == 600

    def test_missing_file_fails_with_example(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="osca.verify.toml"):
            load_verify_config(tmp_path / "nonexistent.toml")

    def test_missing_file_error_contains_example(self, tmp_path):
        with pytest.raises(FileNotFoundError) as exc_info:
            load_verify_config(tmp_path / "nonexistent.toml")
        assert "[[verify.commands]]" in str(exc_info.value)

    def test_missing_verify_section(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text('foo = "bar"')
        with pytest.raises(ValueError, match="Unknown top-level keys"):
            load_verify_config(config_file)

    def test_empty_verify_section(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("[verify]\n")
        with pytest.raises(ValueError, match="at least one"):
            load_verify_config(config_file)

    def test_no_commands(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("[verify]\nbase_ref = \"main\"\n")
        with pytest.raises(ValueError, match="at least one"):
            load_verify_config(config_file)

    def test_empty_commands_list(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("[verify]\ncommands = []\n")
        with pytest.raises(ValueError, match="at least one"):
            load_verify_config(config_file)

    def test_unknown_top_level_key(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("""
[verify]
[[verify.commands]]
name = "test"
argv = ["echo"]
[unknown]
foo = "bar"
""")
        with pytest.raises(ValueError, match="Unknown top-level keys"):
            load_verify_config(config_file)

    def test_unknown_verify_key(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("""
[verify]
unknown_key = "val"
[[verify.commands]]
name = "test"
argv = ["echo"]
""")
        with pytest.raises(ValueError, match="Unknown keys in \\[verify\\]"):
            load_verify_config(config_file)

    def test_unknown_command_key(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("""
[[verify.commands]]
name = "test"
argv = ["echo"]
unknown_cmd_key = "val"
""")
        with pytest.raises(ValueError, match="Unknown keys in.*entry 0"):
            load_verify_config(config_file)

    def test_empty_name(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("""
[[verify.commands]]
name = ""
argv = ["echo"]
""")
        with pytest.raises(ValueError, match="non-empty string"):
            load_verify_config(config_file)

    def test_duplicate_names(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("""
[[verify.commands]]
name = "test"
argv = ["echo"]

[[verify.commands]]
name = "test"
argv = ["ls"]
""")
        with pytest.raises(ValueError, match="duplicate"):
            load_verify_config(config_file)

    def test_empty_argv(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("""
[[verify.commands]]
name = "test"
argv = []
""")
        with pytest.raises(ValueError, match="non-empty list"):
            load_verify_config(config_file)

    def test_empty_argv_entry(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("""
[[verify.commands]]
name = "test"
argv = ["echo", ""]
""")
        with pytest.raises(ValueError, match="non-empty strings"):
            load_verify_config(config_file)

    def test_negative_timeout(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("""
[[verify.commands]]
name = "test"
argv = ["echo"]
timeout_seconds = -1
""")
        with pytest.raises(ValueError, match="positive integer"):
            load_verify_config(config_file)

    def test_zero_timeout(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("""
[[verify.commands]]
name = "test"
argv = ["echo"]
timeout_seconds = 0
""")
        with pytest.raises(ValueError, match="positive integer"):
            load_verify_config(config_file)

    def test_invalid_toml(self, tmp_path):
        config_file = tmp_path / "bad.toml"
        config_file.write_text("this is not valid [[[ toml")
        with pytest.raises(Exception):
            load_verify_config(config_file)

    def test_default_timeout_is_600(self, tmp_path):
        config_file = tmp_path / "osca.verify.toml"
        config_file.write_text("""
[[verify.commands]]
name = "test"
argv = ["echo"]
""")
        config = load_verify_config(config_file)
        assert config.commands[0].timeout_seconds == 600
