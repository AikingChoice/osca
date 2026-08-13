"""Tests for the read-only GitHub CLI review client."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import patch

import pytest

from osca.review.gh import GhError, fetch_pr_checks, fetch_pr_view, fetch_review_threads


def _completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def _graphql(thread_page=False, comment_page=False):
    return {
        "data": {"repository": {"pullRequest": {"reviewThreads": {
            "pageInfo": {"hasNextPage": thread_page, "endCursor": None},
            "nodes": [{
                "isResolved": False,
                "isOutdated": False,
                "path": "src/app.py",
                "line": 12,
                "originalLine": 10,
                "diffSide": "RIGHT",
                "comments": {
                    "pageInfo": {"hasNextPage": comment_page, "endCursor": None},
                    "nodes": [{
                        "id": "C1", "url": "https://github.com/o/r/pull/7#x",
                        "body": "Please fix", "createdAt": "2026-01-01",
                        "updatedAt": "2026-01-02", "author": {"login": "reviewer"},
                        "replyTo": None,
                    }],
                },
            }],
        }}}}
    }


def test_pr_view_uses_explicit_repo_number_and_shell_false():
    payload = {"number": 7, "title": "PR"}
    with patch("subprocess.run", return_value=_completed(json.dumps(payload))) as run:
        assert fetch_pr_view("owner", "repo", 7) == payload
    argv = run.call_args.args[0]
    assert argv[:4] == ["gh", "pr", "view", "7"]
    assert argv[argv.index("-R") + 1] == "owner/repo"
    assert run.call_args.kwargs["shell"] is False
    assert run.call_args.kwargs["timeout"] == 30
    assert run.call_args.kwargs["encoding"] == "utf-8"


def test_checks_exit_8_is_valid_pending_json():
    data = [{"name": "CI", "state": "PENDING", "bucket": "pending"}]
    with patch("subprocess.run", return_value=_completed(json.dumps(data), returncode=8)):
        checks = fetch_pr_checks("owner", "repo", 7)
    assert checks[0].name == "CI"
    assert checks[0].bucket == "pending"


@pytest.mark.parametrize("payload", ["{}", "null", "[1]"])
def test_checks_rejects_non_array_or_non_object_items(payload):
    with patch("subprocess.run", return_value=_completed(payload)):
        with pytest.raises(GhError):
            fetch_pr_checks("owner", "repo", 7)


def test_graphql_uses_typed_number_and_parses_comment():
    with patch("subprocess.run", return_value=_completed(json.dumps(_graphql()))) as run:
        threads = fetch_review_threads("owner", "repo", 7)
    argv = run.call_args.args[0]
    assert ["-f", "owner=owner"] == argv[3:5]
    assert "repo=repo" in argv
    assert "number=7" in argv
    assert threads[0].comments[0].author == "reviewer"


@pytest.mark.parametrize("thread_page,comment_page", [(True, False), (False, True)])
def test_graphql_rejects_incomplete_pagination(thread_page, comment_page):
    payload = _graphql(thread_page=thread_page, comment_page=comment_page)
    with patch("subprocess.run", return_value=_completed(json.dumps(payload))):
        with pytest.raises(GhError, match="pagination"):
            fetch_review_threads("owner", "repo", 7)


def test_graphql_errors_are_not_treated_as_empty_data():
    payload = {"data": {"repository": None}, "errors": [{"message": "denied"}]}
    with patch("subprocess.run", return_value=_completed(json.dumps(payload))):
        with pytest.raises(GhError, match="GraphQL returned errors"):
            fetch_review_threads("owner", "repo", 7)


def test_malformed_json_and_command_failure_are_clear():
    with patch("subprocess.run", return_value=_completed("{")):
        with pytest.raises(GhError, match="malformed JSON"):
            fetch_pr_view("owner", "repo", 7)
    with patch("subprocess.run", return_value=_completed("", "auth failed", 1)):
        with pytest.raises(GhError, match="auth failed"):
            fetch_pr_view("owner", "repo", 7)
