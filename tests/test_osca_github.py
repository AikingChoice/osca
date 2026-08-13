"""Tests for OSCA GitHub URL parsing and metadata collection."""

from unittest.mock import patch, MagicMock

import pytest

from osca.github import parse_github_url, fetch_metadata, _fallback_metadata
from osca.models import TargetType, URLTarget


class TestParseGithubUrl:
    """Test GitHub URL parsing for issues and PRs."""

    def test_pr_url(self):
        target = parse_github_url("https://github.com/owner/repo/pull/123")
        assert target.owner == "owner"
        assert target.repo == "repo"
        assert target.number == 123
        assert target.target_type == TargetType.PR

    def test_issue_url(self):
        target = parse_github_url("https://github.com/owner/repo/issues/456")
        assert target.owner == "owner"
        assert target.repo == "repo"
        assert target.number == 456
        assert target.target_type == TargetType.ISSUE

    def test_http_url(self):
        target = parse_github_url("http://github.com/a/b/pull/1")
        assert target.owner == "a"
        assert target.repo == "b"
        assert target.number == 1

    def test_full_repo_property(self):
        target = parse_github_url("https://github.com/myorg/myrepo/issues/42")
        assert target.full_repo == "myorg/myrepo"

    def test_url_preserved(self):
        url = "https://github.com/owner/repo/issues/10"
        target = parse_github_url(url)
        assert target.url == url

    def test_trailing_slash(self):
        target = parse_github_url("https://github.com/o/r/pull/5/")
        assert target.owner == "o"
        assert target.number == 5

    def test_whitespace_stripped(self):
        target = parse_github_url("  https://github.com/o/r/pull/1  ")
        assert target.owner == "o"

    def test_invalid_url_no_kind(self):
        with pytest.raises(ValueError, match="Not a valid GitHub issue or PR URL"):
            parse_github_url("https://github.com/owner/repo")

    def test_invalid_url_wrong_host(self):
        with pytest.raises(ValueError):
            parse_github_url("https://gitlab.com/owner/repo/pull/123")

    def test_invalid_url_garbage(self):
        with pytest.raises(ValueError):
            parse_github_url("not-a-url")

    def test_invalid_url_releases(self):
        with pytest.raises(ValueError):
            parse_github_url("https://github.com/owner/repo/releases/1")

    def test_rejects_suffix_after_number(self):
        with pytest.raises(ValueError):
            parse_github_url("https://github.com/owner/repo/issues/1evil")

    def test_large_number(self):
        target = parse_github_url("https://github.com/o/r/issues/999999")
        assert target.number == 999999


class TestFetchMetadata:
    """Test metadata fetching with gh fallback."""

    def test_fallback_when_gh_unavailable(self):
        with patch("osca.github._gh_available", return_value=False):
            meta = fetch_metadata("https://github.com/owner/repo/pull/42")

        assert meta.number == 42
        assert meta.repository == "owner/repo"
        assert meta.author == "unknown"
        assert meta.title == "PR #42"

    def test_fallback_for_issue(self):
        with patch("osca.github._gh_available", return_value=False):
            meta = fetch_metadata("https://github.com/owner/repo/issues/99")

        assert meta.number == 99
        assert meta.title == "Issue #99"
        assert meta.repository == "owner/repo"

    def test_fallback_via_monkeypatch(self, monkeypatch):
        monkeypatch.setattr("osca.github._gh_available", lambda: False)
        meta = fetch_metadata("https://github.com/org/project/pull/7")

        assert meta.number == 7
        assert meta.repository == "org/project"
        assert meta.author == "unknown"

    def test_gh_success_pr(self):
        gh_output = {
            "number": 42,
            "title": "Fix the bug",
            "url": "https://github.com/owner/repo/pull/42",
            "author": {"login": "contributor"},
            "body": "This fixes it",
            "state": "OPEN",
            "repository": {"nameWithOwner": "owner/repo"},
            "baseRefName": "main",
            "headRefName": "fix-bug",
        }

        with patch("osca.github._gh_available", return_value=True):
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = MagicMock(
                    returncode=0,
                    stdout=__import__("json").dumps(gh_output),
                    stderr="",
                )
                meta = fetch_metadata("https://github.com/owner/repo/pull/42")

        assert meta.number == 42
        assert meta.title == "Fix the bug"
        assert meta.author == "contributor"
        assert meta.base_ref == "main"
        assert meta.head_ref == "fix-bug"
        assert meta.body == "This fixes it"
        assert meta.state == "OPEN"

    def test_gh_success_issue(self):
        gh_output = {
            "number": 10,
            "title": "Bug report",
            "url": "https://github.com/owner/repo/issues/10",
            "author": {"login": "reporter"},
            "body": "It is broken",
            "state": "OPEN",
            "repository": {"nameWithOwner": "owner/repo"},
        }

        with patch("osca.github._gh_available", return_value=True):
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = MagicMock(
                    returncode=0,
                    stdout=__import__("json").dumps(gh_output),
                    stderr="",
                )
                meta = fetch_metadata("https://github.com/owner/repo/issues/10")

        assert meta.number == 10
        assert meta.title == "Bug report"
        assert meta.author == "reporter"
        assert meta.base_ref == ""
        assert meta.head_ref == ""

    def test_gh_failure_falls_back(self):
        with patch("osca.github._gh_available", return_value=True):
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = MagicMock(
                    returncode=1, stdout="", stderr="error"
                )
                meta = fetch_metadata("https://github.com/owner/repo/pull/5")

        assert meta.number == 5
        assert meta.author == "unknown"

    def test_invalid_url_raises(self):
        with pytest.raises(ValueError):
            fetch_metadata("https://example.com/not-a-pr")
