"""Data models for PR review snapshots."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ReviewCheck:
    """A single CI/PR check result."""

    name: str
    state: str
    bucket: str
    workflow: str
    link: str
    description: str
    started_at: Optional[str] = None
    completed_at: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "state": self.state,
            "bucket": self.bucket,
            "workflow": self.workflow,
            "link": self.link,
            "description": self.description,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ReviewCheck:
        return cls(
            name=data.get("name", ""),
            state=data.get("state", ""),
            bucket=data.get("bucket", ""),
            workflow=data.get("workflow", ""),
            link=data.get("link", ""),
            description=data.get("description", ""),
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
        )


@dataclass
class ReviewComment:
    """A single review comment on a thread."""

    id: str
    author: str
    body: str
    url: str
    created_at: str
    updated_at: str
    reply_to_id: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "author": self.author,
            "body": self.body,
            "url": self.url,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "reply_to_id": self.reply_to_id,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ReviewComment:
        return cls(
            id=data.get("id", ""),
            author=data.get("author", ""),
            body=data.get("body", ""),
            url=data.get("url", ""),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            reply_to_id=data.get("reply_to_id"),
        )


@dataclass
class ReviewThread:
    """A review thread with its comments."""

    is_resolved: bool
    is_outdated: bool
    path: str
    line: Optional[int]
    original_line: Optional[int]
    diff_side: str
    comments: list[ReviewComment] = field(default_factory=list)

    @property
    def is_actionable(self) -> bool:
        """Unresolved and not outdated."""
        return not self.is_resolved and not self.is_outdated

    @property
    def status_label(self) -> str:
        if self.is_resolved:
            return "resolved"
        if self.is_outdated:
            return "outdated"
        return "unresolved"

    def to_dict(self) -> dict:
        return {
            "is_resolved": self.is_resolved,
            "is_outdated": self.is_outdated,
            "path": self.path,
            "line": self.line,
            "original_line": self.original_line,
            "diff_side": self.diff_side,
            "comments": [c.to_dict() for c in self.comments],
        }

    @classmethod
    def from_dict(cls, data: dict) -> ReviewThread:
        return cls(
            is_resolved=data.get("is_resolved", False),
            is_outdated=data.get("is_outdated", False),
            path=data.get("path", ""),
            line=data.get("line"),
            original_line=data.get("original_line"),
            diff_side=data.get("diff_side", ""),
            comments=[
                ReviewComment.from_dict(c)
                for c in data.get("comments", [])
            ],
        )


@dataclass
class ReviewSnapshot:
    """Complete review snapshot from GitHub."""

    timestamp: str
    # PR fields
    number: int
    title: str
    url: str
    state: str
    is_draft: bool
    review_decision: str
    merge_state_status: str
    base_ref_name: str
    head_ref_name: str
    head_ref_oid: str
    author: str
    updated_at: str
    # Collected data
    checks: list[ReviewCheck] = field(default_factory=list)
    threads: list[ReviewThread] = field(default_factory=list)
    report_path: str = ""

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "number": self.number,
            "title": self.title,
            "url": self.url,
            "state": self.state,
            "is_draft": self.is_draft,
            "review_decision": self.review_decision,
            "merge_state_status": self.merge_state_status,
            "base_ref_name": self.base_ref_name,
            "head_ref_name": self.head_ref_name,
            "head_ref_oid": self.head_ref_oid,
            "author": self.author,
            "updated_at": self.updated_at,
            "checks": [c.to_dict() for c in self.checks],
            "threads": [t.to_dict() for t in self.threads],
            "report_path": self.report_path,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ReviewSnapshot:
        return cls(
            timestamp=data.get("timestamp", ""),
            number=data.get("number", 0),
            title=data.get("title", ""),
            url=data.get("url", ""),
            state=data.get("state", ""),
            is_draft=data.get("is_draft", False),
            review_decision=data.get("review_decision", ""),
            merge_state_status=data.get("merge_state_status", ""),
            base_ref_name=data.get("base_ref_name", ""),
            head_ref_name=data.get("head_ref_name", ""),
            head_ref_oid=data.get("head_ref_oid", ""),
            author=data.get("author", ""),
            updated_at=data.get("updated_at", ""),
            checks=[ReviewCheck.from_dict(c) for c in data.get("checks", [])],
            threads=[ReviewThread.from_dict(t) for t in data.get("threads", [])],
            report_path=data.get("report_path", ""),
        )


@dataclass
class LastReviewSync:
    """Compact state summary persisted in OSCAState.

    Contains enough structured data to reload/display without reparsing
    Markdown.  Full bodies may be persisted but are treated as untrusted
    text and never placed into executable prompts.
    """

    timestamp: str
    review_decision: str
    report_path: str
    # Check counts by bucket
    checks_pass: int = 0
    checks_fail: int = 0
    checks_pending: int = 0
    checks_skipping: int = 0
    checks_cancel: int = 0
    checks_unknown: int = 0
    # Thread counts
    threads_actionable: int = 0
    threads_outdated: int = 0
    threads_resolved: int = 0
    # Optional: full bodies for display (untrusted text)
    checks: list[ReviewCheck] = field(default_factory=list)
    threads: list[ReviewThread] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp,
            "review_decision": self.review_decision,
            "report_path": self.report_path,
            "checks_pass": self.checks_pass,
            "checks_fail": self.checks_fail,
            "checks_pending": self.checks_pending,
            "checks_skipping": self.checks_skipping,
            "checks_cancel": self.checks_cancel,
            "checks_unknown": self.checks_unknown,
            "threads_actionable": self.threads_actionable,
            "threads_outdated": self.threads_outdated,
            "threads_resolved": self.threads_resolved,
            "checks": [c.to_dict() for c in self.checks],
            "threads": [t.to_dict() for t in self.threads],
        }

    @classmethod
    def from_dict(cls, data: dict) -> LastReviewSync:
        return cls(
            timestamp=data.get("timestamp", ""),
            review_decision=data.get("review_decision", ""),
            report_path=data.get("report_path", ""),
            checks_pass=data.get("checks_pass", 0),
            checks_fail=data.get("checks_fail", 0),
            checks_pending=data.get("checks_pending", 0),
            checks_skipping=data.get("checks_skipping", 0),
            checks_cancel=data.get("checks_cancel", 0),
            checks_unknown=data.get("checks_unknown", 0),
            threads_actionable=data.get("threads_actionable", 0),
            threads_outdated=data.get("threads_outdated", 0),
            threads_resolved=data.get("threads_resolved", 0),
            checks=[ReviewCheck.from_dict(c) for c in data.get("checks", [])],
            threads=[ReviewThread.from_dict(t) for t in data.get("threads", [])],
        )


@dataclass
class ReviewPlanBinding:
    """Snapshot binding persisted when review-plan succeeds.

    Records the exact review.md bytes (hash), path, and the review-sync
    timestamp used for planning.  review-run re-verifies these before
    executing so that a stale plan cannot silently target a changed report.
    """

    review_plan_path: str
    review_snapshot_timestamp: str
    review_report_hash: str
    review_report_path: str

    def to_dict(self) -> dict:
        return {
            "review_plan_path": self.review_plan_path,
            "review_snapshot_timestamp": self.review_snapshot_timestamp,
            "review_report_hash": self.review_report_hash,
            "review_report_path": self.review_report_path,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ReviewPlanBinding:
        return cls(
            review_plan_path=data["review_plan_path"],
            review_snapshot_timestamp=data["review_snapshot_timestamp"],
            review_report_hash=data["review_report_hash"],
            review_report_path=data["review_report_path"],
        )

    def is_complete(self) -> bool:
        """Return True if all fields are non-empty."""
        return all([
            self.review_plan_path,
            self.review_snapshot_timestamp,
            self.review_report_hash,
            self.review_report_path,
        ])
