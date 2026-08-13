"""GitHub URL parsing and metadata collection for issues and PRs."""

from __future__ import annotations

import json
import re
import subprocess
from typing import Optional

from osca.models import TargetMetadata, TargetType, URLTarget

# Matches https://github.com/owner/repo/issues/123 or /pull/123
_GH_URL_PATTERN = re.compile(
    r"https?://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)"
    r"/(?P<kind>issues|pull)/(?P<number>\d+)/?$"
)


def parse_github_url(url: str) -> URLTarget:
    """Parse a GitHub issue or PR URL into its components.

    Raises ValueError if the URL is not a valid GitHub issue/PR URL.
    """
    match = _GH_URL_PATTERN.match(url.strip())
    if not match:
        raise ValueError(
            f"Not a valid GitHub issue or PR URL: {url}"
        )
    kind = match.group("kind")
    target_type = TargetType.PR if kind == "pull" else TargetType.ISSUE
    return URLTarget(
        owner=match.group("owner"),
        repo=match.group("repo"),
        number=int(match.group("number")),
        target_type=target_type,
        url=url.strip(),
    )


def _gh_available() -> bool:
    """Check if the gh CLI is installed and available."""
    try:
        result = subprocess.run(
            ["gh", "--version"],
            capture_output=True,
            timeout=10,
        )
        return result.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def fetch_metadata(url: str) -> TargetMetadata:
    """Fetch target metadata using gh CLI, with URL-only fallback.

    For issues, requests: number, title, url, author, body, state, repository.
    For PRs, requests the existing useful fields.
    """
    target = parse_github_url(url)

    if _gh_available():
        try:
            return _fetch_via_gh(target)
        except Exception:
            pass  # fall through to URL-only fallback

    return _fallback_metadata(target)


def _fetch_via_gh(target: URLTarget) -> TargetMetadata:
    """Fetch metadata using the gh CLI.

    Raises on any failure so the caller can fall back.
    """
    if target.target_type == TargetType.ISSUE:
        fields = "number,title,url,author,body,state,repository"
        subcommand = ["gh", "issue", "view", str(target.number)]
    else:
        fields = "number,title,url,author,body,state,repository,baseRefName,headRefName"
        subcommand = ["gh", "pr", "view", str(target.number)]

    result = subprocess.run(
        subcommand + ["--json", fields, "-R", target.full_repo],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh failed: {result.stderr.strip()}")

    data = json.loads(result.stdout)

    author = "unknown"
    if isinstance(data.get("author"), dict):
        author = data["author"].get("login", "unknown")
    elif data.get("author"):
        author = str(data["author"])

    repository = target.full_repo
    if isinstance(data.get("repository"), dict):
        repository = data["repository"].get("nameWithOwner", target.full_repo)

    return TargetMetadata(
        number=data.get("number", target.number),
        title=data.get("title", ""),
        url=data.get("url", target.url),
        author=author,
        body=data.get("body", ""),
        state=data.get("state", ""),
        repository=repository,
        base_ref=data.get("baseRefName", ""),
        head_ref=data.get("headRefName", ""),
    )


def _fallback_metadata(target: URLTarget) -> TargetMetadata:
    """Build minimal metadata from the URL alone."""
    kind_label = "Issue" if target.target_type == TargetType.ISSUE else "PR"
    return TargetMetadata(
        number=target.number,
        title=f"{kind_label} #{target.number}",
        url=target.url,
        author="unknown",
        body="",
        state="unknown",
        repository=target.full_repo,
    )
