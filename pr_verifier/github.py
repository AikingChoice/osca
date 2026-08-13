"""GitHub PR metadata collection via gh CLI or URL parsing."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass


@dataclass
class PRMetadata:
    """Metadata about a GitHub pull request."""

    number: int
    title: str
    url: str
    author: str
    base_ref: str
    head_ref: str
    repository: str
    owner: str
    repo: str


_GH_URL_PATTERN = re.compile(
    r"https?://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/pull/(?P<number>\d+)"
)


def parse_pr_url(url: str) -> tuple[str, str, int]:
    """Extract owner, repo, and PR number from a GitHub PR URL.

    Raises ValueError if the URL is not a valid GitHub PR URL.
    """
    match = _GH_URL_PATTERN.match(url)
    if not match:
        raise ValueError(f"Not a valid GitHub PR URL: {url}")
    return match.group("owner"), match.group("repo"), int(match.group("number"))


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


def fetch_pr_metadata(url: str) -> PRMetadata:
    """Fetch PR metadata using gh CLI, falling back to URL parsing.

    Tries gh first. If gh is unavailable or fails, falls back to
    minimal metadata extracted from the URL alone.
    """
    owner, repo, number = parse_pr_url(url)

    if _gh_available():
        try:
            result = subprocess.run(
                [
                    "gh", "pr", "view", url,
                    "--json", "number,title,url,author,baseRefName,headRefName,repository",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                data = json.loads(result.stdout)
                return PRMetadata(
                    number=data.get("number", number),
                    title=data.get("title", ""),
                    url=data.get("url", url),
                    author=data.get("author", {}).get("login", "unknown") if isinstance(data.get("author"), dict) else str(data.get("author", "unknown")),
                    base_ref=data.get("baseRefName", ""),
                    head_ref=data.get("headRefName", ""),
                    repository=data.get("repository", {}).get("nameWithOwner", f"{owner}/{repo}") if isinstance(data.get("repository"), dict) else f"{owner}/{repo}",
                    owner=owner,
                    repo=repo,
                )
        except (subprocess.TimeoutExpired, json.JSONDecodeError, KeyError):
            pass  # fall through to URL-only fallback

    # Fallback: minimal metadata from URL
    return PRMetadata(
        number=number,
        title=f"PR #{number}",
        url=url,
        author="unknown",
        base_ref="unknown",
        head_ref="unknown",
        repository=f"{owner}/{repo}",
        owner=owner,
        repo=repo,
    )
