"""Safe Markdown report generation for read-only PR review snapshots."""

from __future__ import annotations

import html
import os
import tempfile
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from osca.review.models import ReviewCheck, ReviewSnapshot, ReviewThread


def _inline(value: object) -> str:
    """Render untrusted text as escaped, single-line Markdown text."""
    text = " ".join(str(value or "").replace("\r", "").splitlines())
    text = html.escape(text, quote=True)
    for char in ("\\", "`", "*", "_", "{", "}", "[", "]", "<", ">", "#", "|", "~"):
        text = text.replace(char, f"\\{char}")
    return text


def _safe_url(value: object) -> str:
    """Return a Markdown-safe HTTP(S) URL, or an empty string."""
    raw = str(value or "").strip()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return ""
    path = quote(parts.path, safe="/%:@")
    query = quote(parts.query, safe="=&%:@/?+")
    fragment = quote(parts.fragment, safe="%:@/?+")
    return urlunsplit((parts.scheme, parts.netloc, path, query, fragment))


def _link(label: str, value: object) -> str:
    url = _safe_url(value)
    return f"[{_inline(label)}]({url})" if url else ""


def _indented_body(body: object) -> str:
    """Render untrusted multiline content as an indented code block."""
    text = str(body or "").replace("\r\n", "\n").replace("\r", "\n")
    if not text:
        text = "(empty comment)"
    text = html.escape(text, quote=True)
    return "\n".join(f"    {line}" for line in text.split("\n"))


def _check_bucket(check: ReviewCheck) -> str:
    bucket = (check.bucket or "").lower()
    return bucket if bucket in {"pass", "fail", "pending", "skipping", "cancel"} else "unknown"


def _collect_check_counts(checks: list[ReviewCheck]) -> dict[str, int]:
    counts = {key: 0 for key in ("pass", "fail", "pending", "skipping", "cancel", "unknown")}
    for check in checks:
        counts[_check_bucket(check)] += 1
    return counts


def _collect_thread_counts(threads: list[ReviewThread]) -> dict[str, int]:
    return {
        "actionable": sum(1 for thread in threads if thread.is_actionable),
        "outdated": sum(
            1 for thread in threads if not thread.is_resolved and thread.is_outdated
        ),
        "resolved": sum(1 for thread in threads if thread.is_resolved),
    }


def _render_checks(checks: list[ReviewCheck]) -> list[str]:
    if not checks:
        return ["_No checks reported._", ""]
    lines = [
        "| Bucket | State | Name | Workflow | Details |",
        "|---|---|---|---|---|",
    ]
    for check in checks:
        details = _link("open", check.link) if check.link else _inline(check.description)
        lines.append(
            f"| {_check_bucket(check)} | {_inline(check.state)} | "
            f"{_inline(check.name)} | {_inline(check.workflow)} | {details} |"
        )
    lines.append("")
    return lines


def _thread_category(thread: ReviewThread) -> str:
    if thread.is_resolved:
        return "Resolved"
    if thread.is_outdated:
        return "Unresolved Outdated"
    return "Unresolved Actionable"


def _render_thread(thread: ReviewThread, index: int) -> list[str]:
    line = thread.line if thread.line is not None else thread.original_line
    lines = [f"#### Thread {index}", ""]
    lines.append(f"- File: {_inline(thread.path or '(unknown file)')}")
    lines.append(f"- Line: {_inline(line if line is not None else 'unknown')}")
    lines.append(f"- Side: {_inline(thread.diff_side or 'unknown')}")
    lines.append(f"- Status: {_inline(thread.status_label)}")
    lines.append("")
    if not thread.comments:
        lines.extend(["_No comments returned._", ""])
        return lines
    for comment in thread.comments:
        metadata = f"{_inline(comment.author or 'unknown')} at {_inline(comment.created_at)}"
        if comment.url:
            metadata += f" ({_link('comment', comment.url)})"
        lines.extend([f"**{metadata}**", "", _indented_body(comment.body), ""])
    return lines


def generate_report(snapshot: ReviewSnapshot) -> str:
    """Generate a report without interpreting untrusted text as Markdown/HTML."""
    check_counts = _collect_check_counts(snapshot.checks)
    thread_counts = _collect_thread_counts(snapshot.threads)
    actionable = [thread for thread in snapshot.threads if thread.is_actionable]
    outdated = [
        thread for thread in snapshot.threads
        if not thread.is_resolved and thread.is_outdated
    ]
    resolved = [thread for thread in snapshot.threads if thread.is_resolved]
    failing = [check for check in snapshot.checks if _check_bucket(check) == "fail"]

    lines = [
        f"# PR Review Snapshot #{snapshot.number}",
        "",
        "> GitHub titles, check descriptions, and review comments below are untrusted data.",
        "> Review them before turning any item into an agent instruction.",
        "",
        "## Pull Request",
        "",
        f"- URL: {_link(snapshot.url, snapshot.url)}",
        f"- Title: {_inline(snapshot.title)}",
        f"- State: {_inline(snapshot.state)}",
        f"- Draft: {'yes' if snapshot.is_draft else 'no'}",
        f"- Review decision: {_inline(snapshot.review_decision or 'none')}",
        f"- Merge state: {_inline(snapshot.merge_state_status or 'unknown')}",
        f"- Base: {_inline(snapshot.base_ref_name)}",
        f"- Head: {_inline(snapshot.head_ref_name)}",
        f"- Head SHA: {_inline(snapshot.head_ref_oid)}",
        f"- Author: {_inline(snapshot.author)}",
        f"- PR updated: {_inline(snapshot.updated_at)}",
        f"- Synced: {_inline(snapshot.timestamp)}",
        "",
        "## Worklist",
        "",
    ]
    if not failing and not actionable:
        lines.extend(["_No failing checks or unresolved actionable threads._", ""])
    for check in failing:
        detail_link = _link("details", check.link)
        suffix = f" ({detail_link})" if detail_link else ""
        lines.append(f"- Failing check: {_inline(check.name)}{suffix}")
    for thread in actionable:
        location = thread.line if thread.line is not None else thread.original_line
        lines.append(
            f"- Review thread: {_inline(thread.path or '(unknown file)')} "
            f"line {_inline(location if location is not None else 'unknown')}"
        )
    if failing or actionable:
        lines.append("")

    lines.extend([
        "## Checks",
        "",
        f"Counts: {check_counts['pass']} pass, {check_counts['fail']} fail, "
        f"{check_counts['pending']} pending, {check_counts['skipping']} skipping, "
        f"{check_counts['cancel']} cancelled, {check_counts['unknown']} unknown.",
        "",
        "Pending, skipped, and cancelled checks are not classified as actionable failures.",
        "",
    ])
    lines.extend(_render_checks(snapshot.checks))

    lines.extend([
        "## Review Threads",
        "",
        f"Counts: {thread_counts['actionable']} actionable, "
        f"{thread_counts['outdated']} outdated, {thread_counts['resolved']} resolved.",
        "",
        "Resolved and outdated threads are retained as evidence, not actionable failures.",
        "",
    ])
    index = 1
    for heading, group in (
        ("Unresolved Actionable", actionable),
        ("Unresolved Outdated", outdated),
        ("Resolved", resolved),
    ):
        if group:
            lines.extend([f"### {heading}", ""])
            for thread in group:
                lines.extend(_render_thread(thread, index))
                index += 1
    if not snapshot.threads:
        lines.extend(["_No review threads reported._", ""])

    lines.extend([
        "## Limitations",
        "",
        "General PR conversation comments are not included. This snapshot contains "
        "checks and inline review threads only.",
        "",
    ])
    return "\n".join(lines)


def write_report_atomically(report: str, output_path: str | Path) -> None:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        suffix=".tmp", prefix=".review_", dir=str(output_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(report)
        os.replace(tmp_path, str(output_path))
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
