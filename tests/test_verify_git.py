"""Tests for verify git operations: ref resolution, merge-base, baseline isolation."""

import subprocess
from pathlib import Path

import pytest

from osca.verify.git import (
    GitError,
    compute_merge_base,
    create_baseline,
    cleanup_baseline,
    get_head_sha,
    is_dirty,
    resolve_base_ref,
    resolve_ref,
    validate_repo,
)


def _init_git_repo(path: Path) -> Path:
    """Create a minimal git repo with two commits."""
    subprocess.run(["git", "init"], cwd=str(path), capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=str(path), capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=str(path), capture_output=True, check=True,
    )

    # First commit (will be the merge-base).
    (path / "file.txt").write_text("initial", encoding="utf-8")
    subprocess.run(["git", "add", "file.txt"], cwd=str(path), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=str(path), capture_output=True, check=True,
    )

    # Create a branch at this point (will serve as "base").
    subprocess.run(
        ["git", "branch", "base-branch"],
        cwd=str(path), capture_output=True, check=True,
    )

    # Second commit on main (will be HEAD / candidate).
    (path / "file.txt").write_text("candidate change", encoding="utf-8")
    subprocess.run(["git", "add", "file.txt"], cwd=str(path), capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "candidate commit"],
        cwd=str(path), capture_output=True, check=True,
    )

    return path


def _get_first_commit_sha(path: Path) -> str:
    """Get the SHA of the first commit."""
    result = subprocess.run(
        ["git", "rev-list", "--max-parents=0", "HEAD"],
        cwd=str(path), capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()


class TestValidateRepo:
    """Test repository validation."""

    def test_valid_repo(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        validate_repo(repo)  # Should not raise.

    def test_no_git_dir(self, tmp_path):
        repo = tmp_path / "not_a_repo"
        repo.mkdir()
        with pytest.raises(GitError, match="Not a git repository"):
            validate_repo(repo)

    def test_empty_git_dir(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        with pytest.raises(GitError, match="no HEAD commit"):
            validate_repo(repo)


class TestGetHeadSha:
    """Test HEAD SHA resolution."""

    def test_returns_full_sha(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        sha = get_head_sha(repo)
        assert len(sha) == 40
        assert all(c in "0123456789abcdef" for c in sha)


class TestIsDirty:
    """Test dirty working tree detection."""

    def test_clean_repo(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        assert is_dirty(repo) is False

    def test_dirty_tracked_change(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        (repo / "file.txt").write_text("modified", encoding="utf-8")
        assert is_dirty(repo) is True

    def test_dirty_untracked_file(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        (repo / "new_file.txt").write_text("new", encoding="utf-8")
        assert is_dirty(repo) is True

    def test_ignored_workspace_is_not_dirty(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        workspace = repo / ".osca"
        workspace.mkdir()
        (workspace / "state.json").write_text("{}", encoding="utf-8")
        assert is_dirty(repo, ignored_paths=[workspace]) is False


class TestResolveRef:
    """Test git ref resolution."""

    def test_resolve_branch(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        sha = resolve_ref("main", repo)
        assert len(sha) == 40

    def test_resolve_nonexistent_ref(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        with pytest.raises(GitError, match="Cannot resolve ref"):
            resolve_ref("nonexistent-branch", repo)


class TestComputeMergeBase:
    """Test merge-base computation."""

    def test_merge_base_exists(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        head = get_head_sha(repo)
        first = _get_first_commit_sha(repo)
        mb = compute_merge_base(head, "base-branch", repo)
        assert mb == first

    def test_no_merge_base(self, tmp_path):
        # Create two unrelated repos.
        repo1 = tmp_path / "repo1"
        repo1.mkdir()
        _init_git_repo(repo1)

        repo2 = tmp_path / "repo2"
        repo2.mkdir()
        _init_git_repo(repo2)
        (repo2 / "unique.txt").write_text("second repository", encoding="utf-8")
        subprocess.run(
            ["git", "add", "unique.txt"], cwd=repo2, capture_output=True, check=True
        )
        subprocess.run(
            ["git", "commit", "-m", "unique history"],
            cwd=repo2, capture_output=True, check=True,
        )

        sha1 = get_head_sha(repo1)
        sha2 = get_head_sha(repo2)

        with pytest.raises(GitError, match="No merge-base"):
            compute_merge_base(sha1, sha2, repo1)


class TestResolveBaseRef:
    """Test base ref resolution with priority order."""

    def test_cli_base_wins(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        ref_name, sha = resolve_base_ref(repo, cli_base="base-branch")
        assert ref_name == "base-branch"
        assert len(sha) == 40

    def test_config_base_ref(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        ref_name, sha = resolve_base_ref(repo, config_base_ref="base-branch")
        assert ref_name == "base-branch"

    def test_target_base_ref_local_branch(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        ref_name, sha = resolve_base_ref(repo, target_base_ref="base-branch")
        assert ref_name == "base-branch"

    def test_ambiguous_ref_fails(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        with pytest.raises(GitError, match="Cannot infer base ref"):
            resolve_base_ref(repo)

    def test_nonexistent_ref_fails(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        with pytest.raises(GitError, match="Cannot resolve ref"):
            resolve_base_ref(repo, cli_base="nonexistent")

    def test_exact_github_repository_remote_wins(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        sha = resolve_ref("base-branch", repo)
        subprocess.run(
            ["git", "remote", "add", "fork", "https://github.com/me/repo.git"],
            cwd=repo, capture_output=True, check=True,
        )
        subprocess.run(
            ["git", "remote", "add", "source", "git@github.com:owner/repo.git"],
            cwd=repo, capture_output=True, check=True,
        )
        subprocess.run(
            ["git", "update-ref", "refs/remotes/fork/main", sha],
            cwd=repo, capture_output=True, check=True,
        )
        subprocess.run(
            ["git", "update-ref", "refs/remotes/source/main", sha],
            cwd=repo, capture_output=True, check=True,
        )

        ref, resolved = resolve_base_ref(
            repo, target_base_ref="main", target_repository="owner/repo"
        )
        assert ref == "source/main"
        assert resolved == sha

    def test_multiple_nonpreferred_remotes_are_ambiguous(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        sha = resolve_ref("base-branch", repo)
        for name in ("one", "two"):
            subprocess.run(
                ["git", "remote", "add", name, f"https://example.com/{name}.git"],
                cwd=repo, capture_output=True, check=True,
            )
            subprocess.run(
                ["git", "update-ref", f"refs/remotes/{name}/release", sha],
                cwd=repo, capture_output=True, check=True,
            )

        with pytest.raises(GitError, match="multiple remotes"):
            resolve_base_ref(repo, target_base_ref="release")


class TestCreateBaseline:
    """Test baseline directory creation."""

    def test_creates_baseline_at_merge_base(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        first_sha = _get_first_commit_sha(repo)
        baselines_root = tmp_path / "baselines"

        baseline_dir = create_baseline(repo, first_sha, baselines_root)
        try:
            assert baseline_dir.exists()
            # Verify the baseline is at the merge-base commit.
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=str(baseline_dir),
                capture_output=True, text=True,
            )
            assert result.stdout.strip() == first_sha
            # Verify file content is the initial version.
            assert (baseline_dir / "file.txt").read_text(encoding="utf-8") == "initial"
        finally:
            cleanup_baseline(baseline_dir, baselines_root)

    def test_baseline_does_not_modify_candidate(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        first_sha = _get_first_commit_sha(repo)
        baselines_root = tmp_path / "baselines"

        # Record candidate HEAD before.
        head_before = get_head_sha(repo)

        baseline_dir = create_baseline(repo, first_sha, baselines_root)
        try:
            # Candidate HEAD should be unchanged.
            head_after = get_head_sha(repo)
            assert head_before == head_after
        finally:
            cleanup_baseline(baseline_dir, baselines_root)

    def test_cleanup_removes_directory(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        first_sha = _get_first_commit_sha(repo)
        baselines_root = tmp_path / "baselines"

        baseline_dir = create_baseline(repo, first_sha, baselines_root)
        assert baseline_dir.exists()
        cleanup_baseline(baseline_dir, baselines_root)
        assert not baseline_dir.exists()

    def test_cleanup_missing_dir_is_noop(self, tmp_path):
        root = tmp_path / "baselines"
        cleanup_baseline(root / "baseline-missing", root)

    def test_each_baseline_is_unique(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _init_git_repo(repo)
        first_sha = _get_first_commit_sha(repo)
        baselines_root = tmp_path / "baselines"

        dir1 = create_baseline(repo, first_sha, baselines_root)
        dir2 = create_baseline(repo, first_sha, baselines_root)
        try:
            assert dir1 != dir2
            assert dir1.exists()
            assert dir2.exists()
        finally:
            cleanup_baseline(dir1, baselines_root)
            cleanup_baseline(dir2, baselines_root)

    def test_cleanup_refuses_path_outside_root(self, tmp_path):
        root = tmp_path / "baselines"
        outside = tmp_path / "baseline-outside"
        outside.mkdir()
        with pytest.raises(GitError, match="Refusing"):
            cleanup_baseline(outside, root)
        assert outside.exists()
