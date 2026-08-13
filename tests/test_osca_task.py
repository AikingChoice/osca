"""Tests for OSCA task.md generation."""

from pathlib import Path

import pytest

from osca.models import LifecycleStatus, OSCAState, TargetMetadata, TargetType
from osca.task import generate_task_md, write_task_file


def _make_state(**overrides) -> OSCAState:
    defaults = dict(
        target=TargetMetadata(
            number=42,
            title="Test Issue",
            url="https://github.com/owner/repo/issues/42",
            author="tester",
            body="Fix this please",
            state="OPEN",
            repository="owner/repo",
        ),
        target_type=TargetType.ISSUE,
        repo_path="/tmp/repo",
        workspace="/tmp/repo/.osca",
        task_path="/tmp/repo/.osca/task.md",
        lifecycle=LifecycleStatus.READY,
    )
    defaults.update(overrides)
    return OSCAState(**defaults)


class TestGenerateTaskMd:
    """Test task.md content generation."""

    def test_contains_issue_metadata(self):
        state = _make_state()
        content = generate_task_md(state)

        assert "Issue #42" in content
        assert "Test Issue" in content
        assert "tester" in content
        assert "owner/repo" in content
        assert "OPEN" in content

    def test_contains_pr_metadata(self):
        target = TargetMetadata(
            number=10,
            title="Add feature",
            url="https://github.com/org/project/pull/10",
            author="dev",
            body="",
            state="OPEN",
            repository="org/project",
            base_ref="main",
            head_ref="feature",
        )
        state = _make_state(target=target, target_type=TargetType.PR)
        content = generate_task_md(state)

        assert "Pull Request #10" in content
        assert "main" in content
        assert "feature" in content

    def test_contains_body(self):
        state = _make_state()
        content = generate_task_md(state)

        assert "Fix this please" in content
        assert "untrusted requirements material" in content

    def test_empty_body_placeholder(self):
        target = TargetMetadata(
            number=1, title="t", url="u", author="a",
            body="", state="", repository="r",
        )
        state = _make_state(target=target)
        content = generate_task_md(state)

        assert "No description provided" in content

    def test_contains_repo_path(self):
        state = _make_state()
        content = generate_task_md(state)

        assert "/tmp/repo" in content

    def test_contains_scope_section(self):
        state = _make_state()
        content = generate_task_md(state)

        assert "## Scope" in content
        assert "Make changes only within the repository" in content

    def test_contains_acceptance_criteria(self):
        state = _make_state()
        content = generate_task_md(state)

        assert "## Acceptance Criteria" in content
        assert "Code changes address the objective" in content

    def test_contains_constraints(self):
        state = _make_state()
        content = generate_task_md(state)

        assert "Do NOT" in content
        assert "commit" in content
        assert "push" in content
        assert "pull request" in content
        assert "outside the repository" in content

    def test_contains_summary_section(self):
        state = _make_state()
        content = generate_task_md(state)

        assert "## Summary" in content
        assert "Files changed" in content


class TestWriteTaskFile:
    """Test writing task.md to disk."""

    def test_writes_file(self, tmp_path):
        ws = str(tmp_path / "ws")
        state = _make_state(workspace=ws)
        path = write_task_file(state)

        assert path.exists()
        assert path.name == "task.md"
        content = path.read_text(encoding="utf-8")
        assert "Issue #42" in content

    def test_creates_workspace_dir(self, tmp_path):
        ws = str(tmp_path / "nested" / "ws")
        state = _make_state(workspace=ws)
        path = write_task_file(state)

        assert path.exists()
