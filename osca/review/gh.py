"""GitHub CLI queries for PR review data.

All queries use subprocess.run with argv lists and shell=False.
UTF-8-safe decoding, finite timeouts, and clear redacted errors.
"""

from __future__ import annotations

import json
import os
import subprocess

from osca.review.models import ReviewCheck, ReviewComment, ReviewThread


# Default timeout for gh commands (seconds).
_GH_TIMEOUT = 30

# GraphQL query for review threads.
_REVIEW_THREADS_QUERY = """query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      reviewThreads(first: 100) {
        pageInfo { hasNextPage endCursor }
        nodes {
          isResolved
          isOutdated
          path
          line
          originalLine
          diffSide
          comments(first: 100) {
            pageInfo { hasNextPage endCursor }
            nodes {
              id
              url
              body
              createdAt
              updatedAt
              author { login }
              replyTo { id }
            }
          }
        }
      }
    }
  }
}"""


class GhError(Exception):
    """Raised when a gh CLI query fails."""


def _gh_executable() -> str:
    """Return an explicit gh override or the default executable name."""
    return os.environ.get("OSCA_GH_COMMAND", "").strip() or "gh"


def _gh_argv(*args: str) -> list[str]:
    return [_gh_executable(), *args]


def _run_gh(argv: list[str], timeout: int = _GH_TIMEOUT) -> subprocess.CompletedProcess:
    """Run a gh CLI command and return the result.

    Raises GhError on FileNotFoundError (gh not installed) or timeout.
    """
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )
    except FileNotFoundError as e:
        raise GhError(f"gh CLI not found: {e}") from e
    except subprocess.TimeoutExpired as e:
        raise GhError(f"gh CLI timed out after {timeout}s") from e
    return result


def _error_detail(stderr: str) -> str:
    """Return a short single-line error without echoing command arguments."""
    detail = " ".join((stderr or "").strip().split())
    return detail[:500] or "no error details"


def check_gh_available() -> bool:
    """Check if gh is installed and authenticated."""
    try:
        result = _run_gh(_gh_argv("auth", "status"))
        return result.returncode == 0
    except GhError:
        return False


def fetch_pr_view(owner: str, repo: str, number: int) -> dict:
    """Fetch PR summary via gh pr view.

    Returns parsed JSON with fields:
    number, title, url, state, isDraft, reviewDecision, mergeStateStatus,
    baseRefName, headRefName, headRefOid, author, updatedAt.

    Raises GhError on failure.
    """
    full_repo = f"{owner}/{repo}"
    fields = (
        "number,title,url,state,isDraft,reviewDecision,"
        "mergeStateStatus,baseRefName,headRefName,headRefOid,author,updatedAt"
    )
    argv = _gh_argv(
        "pr", "view", str(number),
        "-R", full_repo,
        "--json", fields,
    )
    result = _run_gh(argv)
    if result.returncode != 0:
        raise GhError(
            f"gh pr view failed (exit {result.returncode}): "
            f"{_error_detail(result.stderr)}"
        )
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        raise GhError(f"gh pr view returned malformed JSON: {e}") from e
    if not isinstance(data, dict):
        raise GhError("gh pr view returned a non-object JSON value")
    return data


def fetch_pr_checks(owner: str, repo: str, number: int) -> list[ReviewCheck]:
    """Fetch PR checks via gh pr checks.

    Exit code 8 means pending checks but valid JSON — treated as success.

    Raises GhError on failure.
    """
    full_repo = f"{owner}/{repo}"
    fields = "name,state,bucket,workflow,link,description,startedAt,completedAt"
    argv = _gh_argv(
        "pr", "checks", str(number),
        "-R", full_repo,
        "--json", fields,
    )
    result = _run_gh(argv)

    # Exit code 8 = pending checks, still valid JSON.
    if result.returncode not in (0, 8):
        raise GhError(
            f"gh pr checks failed (exit {result.returncode}): "
            f"{_error_detail(result.stderr)}"
        )

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        raise GhError(f"gh pr checks returned malformed JSON: {e}") from e
    if not isinstance(data, list):
        raise GhError("gh pr checks returned a non-array JSON value")

    checks: list[ReviewCheck] = []
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise GhError(f"gh pr checks item {index} is not an object")
        checks.append(ReviewCheck(
            name=item.get("name", ""),
            state=item.get("state", ""),
            bucket=item.get("bucket", ""),
            workflow=item.get("workflow", ""),
            link=item.get("link", ""),
            description=item.get("description", ""),
            started_at=item.get("startedAt"),
            completed_at=item.get("completedAt"),
        ))
    return checks


def fetch_review_threads(owner: str, repo: str, number: int) -> list[ReviewThread]:
    """Fetch review threads via GraphQL.

    Includes up to 100 threads with up to 100 comments each.
    If either threads or comments indicate more pages, raises GhError
    rather than silently producing incomplete evidence.

    Raises GhError on failure.
    """
    argv = _gh_argv(
        "api", "graphql",
        "-f", f"owner={owner}",
        "-f", f"repo={repo}",
        "-F", f"number={number}",
        "-f", f"query={_REVIEW_THREADS_QUERY}",
    )
    result = _run_gh(argv)
    if result.returncode != 0:
        raise GhError(
            f"gh api graphql failed (exit {result.returncode}): "
            f"{_error_detail(result.stderr)}"
        )

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        raise GhError(f"gh api graphql returned malformed JSON: {e}") from e
    if not isinstance(data, dict):
        raise GhError("gh api graphql returned a non-object JSON value")
    if data.get("errors"):
        raise GhError("GitHub GraphQL returned errors; review data is incomplete")

    # Navigate to reviewThreads.
    try:
        pr_data = data["data"]["repository"]["pullRequest"]
        threads_data = pr_data["reviewThreads"]
    except (KeyError, TypeError) as e:
        raise GhError(f"Unexpected GraphQL response structure: {e}") from e

    # Check pagination — fail clearly if more pages exist.
    thread_page_info = threads_data.get("pageInfo", {})
    if thread_page_info.get("hasNextPage", False):
        raise GhError(
            "Review threads exceed 100 items; pagination not supported in this phase"
        )

    threads: list[ReviewThread] = []
    thread_nodes = threads_data.get("nodes") or []
    if not isinstance(thread_nodes, list):
        raise GhError("Unexpected GraphQL reviewThreads.nodes value")
    for thread_index, thread_node in enumerate(thread_nodes):
        if not isinstance(thread_node, dict):
            raise GhError(f"Review thread {thread_index} is not an object")
        comments_data = thread_node.get("comments", {})
        if not isinstance(comments_data, dict):
            raise GhError(f"Review thread {thread_index} has invalid comments data")
        comment_page_info = comments_data.get("pageInfo", {})
        if comment_page_info.get("hasNextPage", False):
            raise GhError(
                "Review thread comments exceed 100 items; "
                "pagination not supported in this phase"
            )

        comments: list[ReviewComment] = []
        comment_nodes = comments_data.get("nodes") or []
        if not isinstance(comment_nodes, list):
            raise GhError(f"Review thread {thread_index} has invalid comment nodes")
        for comment_index, comment_node in enumerate(comment_nodes):
            if not isinstance(comment_node, dict):
                raise GhError(
                    f"Review thread {thread_index} comment {comment_index} "
                    "is not an object"
                )
            author_data = comment_node.get("author") or {}
            if not isinstance(author_data, dict):
                author_data = {}
            reply_to_data = comment_node.get("replyTo")
            comments.append(ReviewComment(
                id=comment_node.get("id", ""),
                author=author_data.get("login", ""),
                body=comment_node.get("body", ""),
                url=comment_node.get("url", ""),
                created_at=comment_node.get("createdAt", ""),
                updated_at=comment_node.get("updatedAt", ""),
                reply_to_id=reply_to_data.get("id") if reply_to_data else None,
            ))

        threads.append(ReviewThread(
            is_resolved=thread_node.get("isResolved", False),
            is_outdated=thread_node.get("isOutdated", False),
            path=thread_node.get("path", ""),
            line=thread_node.get("line"),
            original_line=thread_node.get("originalLine"),
            diff_side=thread_node.get("diffSide", ""),
            comments=comments,
        ))

    return threads
