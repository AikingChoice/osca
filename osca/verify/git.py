"""Git operations for verification: ref resolution, merge-base, baseline isolation."""

from __future__ import annotations

import shutil
import subprocess
import uuid
import re
from pathlib import Path
from typing import Optional


class GitError(Exception):
    """Raised on git operation failures."""


def _run_git(args: list[str], cwd: str | Path) -> subprocess.CompletedProcess[str]:
    """Run a git command and return the result.

    Raises GitError on FileNotFoundError (git not installed).
    """
    try:
        return subprocess.run(
            ["git"] + args,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=30,
        )
    except FileNotFoundError:
        raise GitError("git is not installed or not on PATH")
    except subprocess.TimeoutExpired:
        raise GitError(f"git command timed out: git {' '.join(args)}")


def validate_repo(repo_path: Path) -> None:
    """Validate that repo_path is a Git repository with a HEAD commit.

    Raises GitError if validation fails.
    """
    if not (repo_path / ".git").exists():
        raise GitError(f"Not a git repository (no .git found): {repo_path}")

    result = _run_git(["rev-parse", "--verify", "HEAD^{commit}"], repo_path)
    if result.returncode != 0:
        raise GitError(
            "Repository has no HEAD commit. "
            "Ensure at least one commit exists."
        )


def get_head_sha(repo_path: Path) -> str:
    """Return the full SHA of HEAD.

    Raises GitError on failure.
    """
    result = _run_git(["rev-parse", "--verify", "HEAD^{commit}"], repo_path)
    if result.returncode != 0:
        raise GitError(f"Failed to resolve HEAD: {result.stderr.strip()}")
    return result.stdout.strip()


def is_dirty(
    repo_path: Path,
    ignored_paths: list[Path] | None = None,
) -> bool:
    """Check whether the working tree has tracked or untracked changes.

    Does not modify the repository.
    """
    args = ["status", "--porcelain", "--untracked-files=all", "--", "."]
    for ignored in ignored_paths or []:
        try:
            relative = ignored.resolve().relative_to(repo_path.resolve())
        except ValueError:
            continue
        relative_text = relative.as_posix()
        if relative_text and relative_text != ".":
            args.append(f":(exclude){relative_text}")
    result = _run_git(args, repo_path)
    if result.returncode != 0:
        return False
    return bool(result.stdout.strip())


def resolve_ref(ref: str, repo_path: Path) -> str:
    """Resolve a git ref to a full commit SHA.

    Uses ``git rev-parse --verify <ref>^{commit}``.
    Raises GitError if the ref cannot be resolved.
    """
    result = _run_git(["rev-parse", "--verify", f"{ref}^{{commit}}"], repo_path)
    if result.returncode != 0:
        raise GitError(
            f"Cannot resolve ref '{ref}': {result.stderr.strip()}\n"
            "Use --base to specify the base ref explicitly."
        )
    return result.stdout.strip()


def compute_merge_base(commit_a: str, commit_b: str, repo_path: Path) -> str:
    """Compute the merge-base of two commits.

    Raises GitError if no merge-base exists.
    """
    result = _run_git(["merge-base", commit_a, commit_b], repo_path)
    if result.returncode != 0:
        raise GitError(
            f"No merge-base found between {commit_a[:12]} and {commit_b[:12]}"
        )
    return result.stdout.strip()


def _list_remotes(repo_path: Path) -> dict[str, str]:
    """Return a mapping of remote names to their URLs."""
    result = _run_git(["remote", "-v"], repo_path)
    if result.returncode != 0:
        return {}
    remotes: dict[str, str] = {}
    for line in result.stdout.strip().splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "(fetch)":
            remotes[parts[0]] = parts[1]
    return remotes


def _remote_has_ref(remote: str, ref: str, repo_path: Path) -> bool:
    """Check if a remote ref exists locally as <remote>/<ref>."""
    result = _run_git(
        ["rev-parse", "--verify", f"{remote}/{ref}^{{commit}}"], repo_path
    )
    return result.returncode == 0


def _github_repository(url: str) -> str:
    """Extract a normalized owner/repo from a GitHub remote URL."""
    cleaned = url.strip().rstrip("/")
    if cleaned.lower().endswith(".git"):
        cleaned = cleaned[:-4]
    match = re.search(r"github\.com[/:]([^/\s:]+/[^/\s]+)$", cleaned, re.IGNORECASE)
    return match.group(1).lower() if match else ""


def resolve_base_ref(
    repo_path: Path,
    cli_base: Optional[str] = None,
    config_base_ref: str = "",
    target_base_ref: str = "",
    target_repository: str = "",
) -> tuple[str, str]:
    """Resolve the base ref and return (ref_name, commit_sha).

    Resolution order:
    1. CLI --base argument
    2. Config base_ref
    3. For PR metadata with known base branch:
       - prefer a remote whose GitHub owner/repo matches target repository,
         then <remote>/<base_ref>
       - otherwise prefer upstream/<base_ref>, then origin/<base_ref>
    4. If no unambiguous local ref exists, raise GitError

    Raises GitError on failure.
    """
    # 1. CLI --base wins.
    if cli_base:
        sha = resolve_ref(cli_base, repo_path)
        return cli_base, sha

    # 2. Config base_ref.
    if config_base_ref:
        sha = resolve_ref(config_base_ref, repo_path)
        return config_base_ref, sha

    # 3. Infer from PR metadata.
    if target_base_ref:
        # Try to find a remote matching the target repository.
        remotes = _list_remotes(repo_path)

        matching = [
            name for name, url in remotes.items()
            if target_repository
            and _github_repository(url) == target_repository.lower().removesuffix(".git")
            and _remote_has_ref(name, target_base_ref, repo_path)
        ]
        if len(matching) == 1:
            candidate = f"{matching[0]}/{target_base_ref}"
            return candidate, resolve_ref(candidate, repo_path)
        if len(matching) > 1:
            raise GitError(
                f"Multiple remotes match '{target_repository}' and contain "
                f"'{target_base_ref}'. Use --base to choose one explicitly."
            )

        # Try upstream/<base_ref>, then origin/<base_ref>.
        for preferred in ("upstream", "origin"):
            if _remote_has_ref(preferred, target_base_ref, repo_path):
                candidate = f"{preferred}/{target_base_ref}"
                sha = resolve_ref(candidate, repo_path)
                return candidate, sha

        # Try the bare ref name itself (might be a local branch).
        try:
            sha = resolve_ref(target_base_ref, repo_path)
            return target_base_ref, sha
        except GitError:
            pass

        candidates = [
            f"{name}/{target_base_ref}"
            for name in remotes
            if _remote_has_ref(name, target_base_ref, repo_path)
        ]
        if len(candidates) == 1:
            return candidates[0], resolve_ref(candidates[0], repo_path)
        if len(candidates) > 1:
            raise GitError(
                f"Base branch '{target_base_ref}' exists on multiple remotes. "
                "Use --base to choose one explicitly."
            )

        raise GitError(
            f"Cannot resolve base ref '{target_base_ref}'. "
            "Use --base to specify it explicitly."
        )

    # 4. Fallback: try upstream/HEAD, origin/HEAD.
    for preferred in ("upstream/HEAD", "origin/HEAD"):
        try:
            sha = resolve_ref(preferred, repo_path)
            return preferred, sha
        except GitError:
            continue

    raise GitError(
        "Cannot infer base ref. Use --base or set base_ref in osca.verify.toml."
    )


def create_baseline(
    repo_path: Path,
    merge_base: str,
    baselines_root: Path,
) -> Path:
    """Create an isolated baseline checkout at the merge-base commit.

    Uses ``git clone --shared --no-checkout`` followed by
    ``git checkout --detach <merge-base>`` to avoid mutating the candidate
    repository's worktree metadata.

    Returns the path to the baseline directory.
    Raises GitError on failure.
    """
    baselines_root.mkdir(parents=True, exist_ok=True)

    # Create a unique directory name.
    baseline_dir = baselines_root / (
        f"baseline-{merge_base[:12]}-{uuid.uuid4().hex[:12]}"
    )

    # Clone with shared objects and no checkout.
    result = subprocess.run(
        ["git", "clone", "--shared", "--no-checkout", str(repo_path), str(baseline_dir)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise GitError(f"Failed to create baseline clone: {result.stderr.strip()}")

    # Checkout the merge-base commit in detached HEAD state.
    result = subprocess.run(
        ["git", "checkout", "--detach", merge_base],
        cwd=str(baseline_dir),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        # Clean up on failure.
        shutil.rmtree(baseline_dir, ignore_errors=True)
        raise GitError(
            f"Failed to checkout merge-base {merge_base[:12]}: "
            f"{result.stderr.strip()}"
        )

    return baseline_dir


def cleanup_baseline(baseline_dir: Path, baselines_root: Path) -> None:
    """Remove an isolated baseline directory.

    Safely handles missing directories. Only deletes inside the expected
    baselines root.
    """
    resolved_dir = baseline_dir.resolve()
    resolved_root = baselines_root.resolve()
    if resolved_dir.parent != resolved_root or not resolved_dir.name.startswith(
        "baseline-"
    ):
        raise GitError(
            f"Refusing to remove path outside baselines root: {resolved_dir}"
        )
    if resolved_dir.exists():
        shutil.rmtree(resolved_dir)
