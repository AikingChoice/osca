"""Tests for GitHub PR URL parsing and metadata fallback."""

import subprocess
from unittest.mock import patch, MagicMock

import pytest

from pr_verifier.github import parse_pr_url, fetch_pr_metadata, PRMetadata


class TestParsePRUrl:
    """Test PR URL parsing."""

    def test_valid_url(self):
        owner, repo, number = parse_pr_url("https://github.com/owner/repo/pull/123")
        assert owner == "owner"
        assert repo == "repo"
        assert number == 123

    def test_valid_url_with_trailing_slash(self):
        owner, repo, number = parse_pr_url("https://github.com/myorg/myrepo/pull/42")
        assert owner == "myorg"
        assert repo == "myrepo"
        assert number == 42

    def test_http_url(self):
        owner, repo, number = parse_pr_url("http://github.com/a/b/pull/1")
        assert owner == "a"
        assert repo == "b"
        assert number == 1

    def test_invalid_url_no_pull(self):
        with pytest.raises(ValueError, match="Not a valid GitHub PR URL"):
            parse_pr_url("https://github.com/owner/repo/issues/123")

    def test_invalid_url_wrong_host(self):
        with pytest.raises(ValueError, match="Not a valid GitHub PR URL"):
            parse_pr_url("https://gitlab.com/owner/repo/pull/123")

    def test_invalid_url_garbage(self):
        with pytest.raises(ValueError, match="Not a valid GitHub PR URL"):
            parse_pr_url("not-a-url")

    def test_large_pr_number(self):
        owner, repo, number = parse_pr_url("https://github.com/o/r/pull/999999")
        assert number == 999999


class TestFetchPRMetadata:
    """Test PR metadata fetching with gh fallback."""

    def test_fallback_when_gh_unavailable(self):
        """When gh is not installed, should fall back to URL parsing."""
        with patch("pr_verifier.github._gh_available", return_value=False):
            pr = fetch_pr_metadata("https://github.com/owner/repo/pull/42")

        assert pr.number == 42
        assert pr.owner == "owner"
        assert pr.repo == "repo"
        assert pr.repository == "owner/repo"
        assert pr.author == "unknown"
        assert pr.base_ref == "unknown"
        assert pr.head_ref == "unknown"

    def test_fallback_when_gh_fails(self):
        """When gh command fails, should fall back to URL parsing."""
        with patch("pr_verifier.github._gh_available", return_value=True):
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="error")
                pr = fetch_pr_metadata("https://github.com/owner/repo/pull/99")

        assert pr.number == 99
        assert pr.owner == "owner"
        assert pr.repo == "repo"

    def test_gh_success(self):
        """When gh succeeds, should use its data."""
        gh_output = {
            "number": 42,
            "title": "Fix the bug",
            "url": "https://github.com/owner/repo/pull/42",
            "author": {"login": "contributor"},
            "baseRefName": "main",
            "headRefName": "fix-bug",
            "repository": {"nameWithOwner": "owner/repo"},
        }

        with patch("pr_verifier.github._gh_available", return_value=True):
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = MagicMock(
                    returncode=0,
                    stdout=__import__("json").dumps(gh_output),
                    stderr="",
                )
                pr = fetch_pr_metadata("https://github.com/owner/repo/pull/42")

        assert pr.number == 42
        assert pr.title == "Fix the bug"
        assert pr.author == "contributor"
        assert pr.base_ref == "main"
        assert pr.head_ref == "fix-bug"
        assert pr.repository == "owner/repo"

    def test_invalid_url_raises(self):
        """Invalid URL should raise ValueError."""
        with pytest.raises(ValueError):
            fetch_pr_metadata("https://example.com/not-a-pr")

    def test_fallback_via_monkeypatch(self, monkeypatch):
        """When gh is unavailable via monkeypatch, should fall back to URL parsing."""
        monkeypatch.setattr("pr_verifier.github._gh_available", lambda: False)
        pr = fetch_pr_metadata("https://github.com/org/project/pull/7")

        assert pr.number == 7
        assert pr.owner == "org"
        assert pr.repo == "project"
        assert pr.repository == "org/project"
        assert pr.author == "unknown"
        assert pr.base_ref == "unknown"
        assert pr.head_ref == "unknown"
        assert pr.title == "PR #7"
