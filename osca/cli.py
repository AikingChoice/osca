"""CLI entry point for osca."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

from osca.github import fetch_metadata, parse_github_url
from osca.models import (
    AgentStatus,
    CommandClassification,
    LifecycleStatus,
    OSCAState,
    OverallClassification,
    TargetMetadata,
    TargetType,
)
from osca.orchestrator import execute_plan, execute_run
from osca.review.execute import ReviewSyncError, review_sync
from osca.review.plan import ReviewPlanError, ReviewRunError, execute_review_plan, execute_review_run
from osca.state import load_state, save_state, state_exists
from osca.task import write_task_file


def _resolve_workspace(workspace_arg: Optional[str]) -> Path:
    """Resolve an explicit workspace or discover ``.osca`` from cwd."""
    return (
        Path(workspace_arg).resolve()
        if workspace_arg
        else (Path.cwd() / ".osca").resolve()
    )


def _resolve_repo(repo_arg: str) -> Path:
    """Resolve and validate a local repository path.

    Must contain a .git directory.
    """
    p = Path(repo_arg).resolve()
    if not (p / ".git").exists():
        raise ValueError(
            f"Not a git repository (no .git found): {p}"
        )
    return p


def _cmd_start(args: argparse.Namespace) -> int:
    """Implement the 'start' command."""
    # Parse and validate URL.
    try:
        target = parse_github_url(args.url)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    # Resolve repo.
    try:
        repo_path = _resolve_repo(args.repo)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    # Determine workspace.
    workspace = Path(args.workspace) if args.workspace else repo_path / ".osca"
    workspace = workspace.resolve()

    # Overwrite protection.
    if state_exists(workspace) and not args.force:
        print(
            f"Error: Workspace already exists at {workspace}. "
            "Use --force to overwrite.",
            file=sys.stderr,
        )
        return 1

    if args.force:
        for stale_name in (
            "plan.md", "review.md", "review-plan.md", "verification.md"
        ):
            stale_path = workspace / stale_name
            if stale_path.exists():
                stale_path.unlink()

    # Fetch metadata.
    try:
        metadata = fetch_metadata(args.url)
    except Exception as e:
        print(f"Error fetching metadata: {e}", file=sys.stderr)
        return 1

    # Build state.
    task_path = str(workspace / "task.md")
    state = OSCAState(
        target=metadata,
        target_type=target.target_type,
        repo_path=str(repo_path),
        workspace=str(workspace),
        task_path=task_path,
        lifecycle=LifecycleStatus.READY,
    )

    # Persist state and generate task.md.
    save_state(state)
    write_task_file(state)

    kind = "Issue" if target.target_type == TargetType.ISSUE else "PR"
    print(f"OSCA initialized for {kind} #{target.number}: {metadata.title}")
    print(f"  Workspace: {workspace}")
    print(f"  Task file: {task_path}")
    print()
    print("Next steps:")
    print(f"  1. Review the task: {task_path}")
    print(
        "  2. Run the planner: python -m osca plan --agent claude "
        f'--workspace "{workspace}"'
    )
    print("  3. Review and edit the generated plan.md")
    print(
        "  4. Run the agent: python -m osca run --agent claude "
        f'--workspace "{workspace}"'
    )

    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    """Implement the 'plan' command."""
    workspace = _resolve_workspace(args.workspace)

    if args.timeout is not None and args.timeout <= 0:
        print("Error: --timeout must be greater than zero.", file=sys.stderr)
        return 1

    agent_name = args.agent or "claude"

    try:
        result = execute_plan(
            workspace=workspace,
            agent_name=agent_name,
            dry_run=args.dry_run,
            timeout=args.timeout,
            force=args.force,
        )
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error: Invalid state: {e}", file=sys.stderr)
        return 1
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyError as e:
        print(f"Error: {e.args[0]}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. State has been saved.", file=sys.stderr)
        return 130

    if args.dry_run:
        # execute_plan already printed the dry-run summary.
        return 0

    if result.status == AgentStatus.COMPLETED and result.stdout.strip():
        plan_path = Path(workspace) / "plan.md"
        print(f"Plan written to: {plan_path}")
        print(f"  Duration: {result.duration_seconds:.1f}s")
        print("  Review and edit plan.md, then run 'osca run'.")
        return 0
    else:
        print(
            f"Planning failed (exit code: {result.exit_code}).",
            file=sys.stderr,
        )
        if result.stderr:
            lines = result.stderr.strip().splitlines()
            for line in lines[-10:]:
                print(f"  {line}", file=sys.stderr)
        if result.status == AgentStatus.COMPLETED and not result.stdout.strip():
            print("  Agent produced no output.", file=sys.stderr)
        return 1


def _cmd_verify(args: argparse.Namespace) -> int:
    """Implement the 'verify' command."""
    from osca.verify.execute import VerifyError, verify as verify_main

    workspace = _resolve_workspace(args.workspace)

    # Resolve config path: CLI arg, or default to <repo>/osca.verify.toml.
    config_path = args.config
    if config_path is None:
        # Try to find the repo path from state to build default path.
        try:
            state = load_state(workspace)
            config_path = str(Path(state.repo_path) / "osca.verify.toml")
        except (FileNotFoundError, ValueError):
            config_path = str(Path.cwd() / "osca.verify.toml")

    try:
        record = verify_main(
            workspace=workspace,
            config_path=config_path,
            base_ref_override=args.base,
            output_path=args.output,
            keep_baseline=args.keep_baseline,
        )
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except VerifyError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error: Invalid verification config: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. Partial state has been saved.", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"Error: Verification failed unexpectedly: {e}", file=sys.stderr)
        return 1

    overall = record.overall
    label = overall.value
    print(f"Verification: {label}")
    print(f"  Report: {record.report_path}")
    print(f"  Candidate: {record.candidate_head[:12]}")
    print(f"  Base: {record.base_ref} ({record.base_commit[:12]})")
    print(f"  Merge-base: {record.merge_base[:12]}")

    # Count command results.
    passed = sum(
        1 for c in record.commands
        if c.classification == CommandClassification.PASSED
    )
    failed = sum(
        1 for c in record.commands
        if c.classification == CommandClassification.CANDIDATE_FAILED
    )
    total = len(record.commands)
    print(f"  Commands: {passed}/{total} passed, {failed} candidate failures")

    # Exit code: 0 for passed/baseline_failed, 1 otherwise.
    if overall in (OverallClassification.PASSED, OverallClassification.BASELINE_FAILED):
        return 0
    return 1


def _cmd_status(args: argparse.Namespace) -> int:
    """Implement the 'status' command."""
    workspace = _resolve_workspace(args.workspace)

    try:
        state = load_state(workspace)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error: Invalid state: {e}", file=sys.stderr)
        return 1

    t = state.target
    kind = "Issue" if state.target_type == TargetType.ISSUE else "PR"
    print(f"Target:    {kind} #{t.number} - {t.title}")
    print(f"URL:       {t.url}")
    print(f"Repo:      {state.repo_path}")
    print(f"Status:    {state.lifecycle.value}")
    print(f"Agent:     {state.selected_agent or '(not selected)'}")
    print(f"Task file: {state.task_path}")

    # Plan information.
    plan_path = state.plan_path or str(Path(state.workspace) / "plan.md")
    print(f"Plan file: {plan_path}")
    if state.last_plan:
        lp = state.last_plan
        print(f"Last plan: {lp.status.value} (exit code: {lp.exit_code})")
        print(f"  Started:   {lp.started_at or 'n/a'}")
        print(f"  Completed: {lp.completed_at or 'n/a'}")
        print(f"  Duration:  {lp.duration_seconds:.1f}s")
        if lp.stdout_file:
            print(f"  Stdout:    {lp.stdout_file}")
        if lp.stderr_file:
            print(f"  Stderr:    {lp.stderr_file}")

    # Implementation run information.
    if state.last_run:
        lr = state.last_run
        print(f"Last run:  {lr.status.value} (exit code: {lr.exit_code})")
        print(f"  Started:   {lr.started_at or 'n/a'}")
        print(f"  Completed: {lr.completed_at or 'n/a'}")
        print(f"  Duration:  {lr.duration_seconds:.1f}s")
        if lr.stdout_file:
            print(f"  Stdout:    {lr.stdout_file}")
        if lr.stderr_file:
            print(f"  Stderr:    {lr.stderr_file}")

    # Verification information.
    if state.last_verification:
        lv = state.last_verification
        print(f"Last verify: {lv.overall.value}")
        print(f"  Report:    {lv.report_path}")
        print(f"  Candidate: {lv.candidate_head[:12]}")
        print(f"  Base:      {lv.base_ref} ({lv.base_commit[:12]})")
        print(f"  Merge-base: {lv.merge_base[:12]}")
        print(f"  Dirty:     {'yes' if lv.dirty else 'no'}")
        print(f"  Config:    {lv.config_path}")
        # Command result counts.
        passed = sum(
            1 for c in lv.commands
            if c.classification == CommandClassification.PASSED
        )
        total = len(lv.commands)
        print(f"  Commands:  {passed}/{total} passed")

    # Review-sync information.
    if state.last_review_sync:
        lr = state.last_review_sync
        print(f"Last review-sync: {lr.timestamp}")
        print(f"  Decision:  {lr.review_decision or 'N/A'}")
        print(
            f"  Checks:    {lr.checks_pass} pass, {lr.checks_fail} fail, "
            f"{lr.checks_pending} pending"
        )
        print(
            f"  Threads:   {lr.threads_actionable} actionable, "
            f"{lr.threads_outdated} outdated, {lr.threads_resolved} resolved"
        )
        print(f"  Report:    {lr.report_path}")

    # Review-plan binding.
    if state.review_plan_path:
        print(f"Review plan: {state.review_plan_path}")
    if state.review_plan_binding:
        rb = state.review_plan_binding
        print(f"  Snapshot:  {rb.review_snapshot_timestamp}")
        print(f"  Report:    {rb.review_report_path}")
        print(f"  Hash:      {rb.review_report_hash[:16]}...")
        if (
            state.last_review_sync is None
            or rb.review_snapshot_timestamp != state.last_review_sync.timestamp
            or rb.review_report_path
            != str(Path(state.last_review_sync.report_path).resolve())
        ):
            print("  Binding:   stale - run 'osca review-plan' again")

    # Last review-plan run.
    if state.last_review_plan:
        lp = state.last_review_plan
        print(f"Last review-plan: {lp.status.value} (exit code: {lp.exit_code})")
        print(f"  Started:   {lp.started_at or 'n/a'}")
        print(f"  Completed: {lp.completed_at or 'n/a'}")
        print(f"  Duration:  {lp.duration_seconds:.1f}s")
        if lp.stdout_file:
            print(f"  Stdout:    {lp.stdout_file}")
        if lp.stderr_file:
            print(f"  Stderr:    {lp.stderr_file}")

    # Last review-run.
    if state.last_review_run:
        lr = state.last_review_run
        print(f"Last review-run: {lr.status.value} (exit code: {lr.exit_code})")
        print(f"  Started:   {lr.started_at or 'n/a'}")
        print(f"  Completed: {lr.completed_at or 'n/a'}")
        print(f"  Duration:  {lr.duration_seconds:.1f}s")
        if lr.stdout_file:
            print(f"  Stdout:    {lr.stdout_file}")
        if lr.stderr_file:
            print(f"  Stderr:    {lr.stderr_file}")

    runs_dir = Path(state.workspace) / "runs"
    if runs_dir.exists():
        print(f"Logs:      {runs_dir}")

    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    """Implement the 'run' command."""
    workspace = _resolve_workspace(args.workspace)

    # Validate state exists and task.md exists.
    try:
        state = load_state(workspace)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error: Invalid state: {e}", file=sys.stderr)
        return 1

    if not Path(state.task_path).exists():
        print(
            f"Error: Task file not found: {state.task_path}. "
            "Run 'osca start' first.",
            file=sys.stderr,
        )
        return 1

    agent_name = args.agent or "claude"

    if args.timeout is not None and args.timeout <= 0:
        print("Error: --timeout must be greater than zero.", file=sys.stderr)
        return 1

    try:
        result = execute_run(
            workspace=workspace,
            agent_name=agent_name,
            dry_run=args.dry_run,
            timeout=args.timeout,
        )
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyError as e:
        print(f"Error: {e.args[0]}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. State has been saved.", file=sys.stderr)
        return 130

    if args.dry_run:
        # execute_run already printed the dry-run summary.
        return 0

    if result.status == AgentStatus.COMPLETED:
        print(f"Agent '{agent_name}' completed successfully.")
        print(f"  Duration: {result.duration_seconds:.1f}s")
        if result.changed_files:
            print(f"  Changed files: {len(result.changed_files)}")
            for f in result.changed_files:
                print(f"    {f}")
        return 0
    else:
        print(
            f"Agent '{agent_name}' failed (exit code: {result.exit_code}).",
            file=sys.stderr,
        )
        if result.stderr:
            # Show last few lines of stderr.
            lines = result.stderr.strip().splitlines()
            for line in lines[-10:]:
                print(f"  {line}", file=sys.stderr)
        return 1


def _cmd_review_sync(args: argparse.Namespace) -> int:
    """Implement the 'review-sync' command."""
    workspace = _resolve_workspace(args.workspace)
    output_path = args.output

    try:
        snapshot, last_sync = review_sync(
            workspace=workspace,
            output_path=output_path,
        )
    except ReviewSyncError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"Error: Review sync failed unexpectedly: {e}", file=sys.stderr)
        return 1

    # Count checks by bucket.
    from osca.review.report import _collect_check_counts, _collect_thread_counts
    cc = _collect_check_counts(snapshot.checks)
    tc = _collect_thread_counts(snapshot.threads)

    print(f"Review synced for PR #{snapshot.number}: {snapshot.title}")
    print(f"  Decision: {snapshot.review_decision or 'N/A'}")
    print(
        f"  Checks: {cc['pass']} pass, {cc['fail']} fail, "
        f"{cc['pending']} pending, {cc['skipping']} skipping, "
        f"{cc['cancel']} cancel, {cc['unknown']} unknown"
    )
    print(
        f"  Threads: {tc['actionable']} actionable, "
        f"{tc['outdated']} outdated, {tc['resolved']} resolved"
    )
    print(f"  Report: {snapshot.report_path}")
    return 0


def _cmd_review_plan(args: argparse.Namespace) -> int:
    """Implement the 'review-plan' command."""
    workspace = _resolve_workspace(args.workspace)

    if args.timeout is not None and args.timeout <= 0:
        print("Error: --timeout must be greater than zero.", file=sys.stderr)
        return 1

    agent_name = args.agent or "claude"

    try:
        result = execute_review_plan(
            workspace=workspace,
            agent_name=agent_name,
            dry_run=args.dry_run,
            timeout=args.timeout,
            force=args.force,
        )
    except ReviewPlanError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error: Invalid state: {e}", file=sys.stderr)
        return 1
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyError as e:
        print(f"Error: {e.args[0]}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. State has been saved.", file=sys.stderr)
        return 130

    if args.dry_run:
        return 0

    if result.status == AgentStatus.COMPLETED and result.stdout.strip():
        plan_path = Path(workspace) / "review-plan.md"
        print(f"Review plan written to: {plan_path}")
        print(f"  Duration: {result.duration_seconds:.1f}s")
        print("  Review and edit review-plan.md, then run 'osca review-run'.")
        return 0
    else:
        print(
            f"Review planning failed (exit code: {result.exit_code}).",
            file=sys.stderr,
        )
        if result.stderr:
            lines = result.stderr.strip().splitlines()
            for line in lines[-10:]:
                print(f"  {line}", file=sys.stderr)
        if result.status == AgentStatus.COMPLETED and not result.stdout.strip():
            print("  Agent produced no output.", file=sys.stderr)
        return 1


def _cmd_review_run(args: argparse.Namespace) -> int:
    """Implement the 'review-run' command."""
    workspace = _resolve_workspace(args.workspace)

    if args.timeout is not None and args.timeout <= 0:
        print("Error: --timeout must be greater than zero.", file=sys.stderr)
        return 1

    agent_name = args.agent or "claude"

    try:
        result = execute_review_run(
            workspace=workspace,
            agent_name=agent_name,
            dry_run=args.dry_run,
            timeout=args.timeout,
        )
    except ReviewRunError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Error: Invalid state: {e}", file=sys.stderr)
        return 1
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyError as e:
        print(f"Error: {e.args[0]}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. State has been saved.", file=sys.stderr)
        return 130

    if args.dry_run:
        return 0

    if result.status == AgentStatus.COMPLETED:
        print(f"Agent '{agent_name}' completed successfully.")
        print(f"  Duration: {result.duration_seconds:.1f}s")
        if result.changed_files:
            print(f"  Changed files: {len(result.changed_files)}")
            for f in result.changed_files:
                print(f"    {f}")
        print()
        print("Next steps:")
        print("  1. Run 'osca verify' to check the changes.")
        print("  2. Inspect the modified files.")
        print(
            "  3. When the updated commit and checks are available on GitHub,"
        )
        print("     run 'osca review-sync' to refresh the review snapshot.")
        return 0
    else:
        print(
            f"Agent '{agent_name}' failed (exit code: {result.exit_code}).",
            file=sys.stderr,
        )
        if result.stderr:
            lines = result.stderr.strip().splitlines()
            for line in lines[-10:]:
                print(f"  {line}", file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="osca",
        description="OSCA: Open Source Contribution Agent - Phase 5",
    )
    subparsers = parser.add_subparsers(dest="command")

    # start
    start_parser = subparsers.add_parser(
        "start",
        help="Initialize an OSCA workspace from a GitHub issue or PR URL",
    )
    start_parser.add_argument(
        "url",
        help="GitHub issue or PR URL",
    )
    start_parser.add_argument(
        "--repo",
        required=True,
        help="Path to the local git repository",
    )
    start_parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace directory (default: <repo>/.osca)",
    )
    start_parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing workspace",
    )

    # plan
    plan_parser = subparsers.add_parser(
        "plan",
        help="Run a read-only planning agent and write plan.md",
    )
    plan_parser.add_argument(
        "--agent",
        default="claude",
        help="Agent adapter to use (default: claude)",
    )
    plan_parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace directory (default: <repo>/.osca)",
    )
    plan_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would run without executing",
    )
    plan_parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="Timeout in seconds for the agent process",
    )
    plan_parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing plan.md",
    )

    # status
    status_parser = subparsers.add_parser(
        "status",
        help="Show current OSCA workspace status",
    )
    status_parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace directory (default: <repo>/.osca)",
    )

    # run
    run_parser = subparsers.add_parser(
        "run",
        help="Execute the coding agent (requires plan.md)",
    )
    run_parser.add_argument(
        "--agent",
        default="claude",
        help="Agent adapter to use (default: claude)",
    )
    run_parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace directory (default: <repo>/.osca)",
    )
    run_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would run without executing",
    )
    run_parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="Timeout in seconds for the agent process",
    )

    # verify
    verify_parser = subparsers.add_parser(
        "verify",
        help="Run baseline-aware verification checks",
    )
    verify_parser.add_argument(
        "--config",
        default=None,
        help="Path to osca.verify.toml (default: <repo>/osca.verify.toml)",
    )
    verify_parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace directory (default: <repo>/.osca)",
    )
    verify_parser.add_argument(
        "--base",
        default=None,
        help="Base git ref (overrides config base_ref)",
    )
    verify_parser.add_argument(
        "--output",
        default=None,
        help="Report output path (default: <workspace>/verification.md)",
    )
    verify_parser.add_argument(
        "--keep-baseline",
        action="store_true",
        help="Keep the isolated baseline directory after verification",
    )

    # review-sync
    review_sync_parser = subparsers.add_parser(
        "review-sync",
        help="Sync PR review data from GitHub (read-only)",
    )
    review_sync_parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace directory (default: <repo>/.osca)",
    )
    review_sync_parser.add_argument(
        "--output",
        default=None,
        help="Report output path (default: <workspace>/review.md)",
    )

    # review-plan
    review_plan_parser = subparsers.add_parser(
        "review-plan",
        help="Generate a remediation plan from review-sync snapshot",
    )
    review_plan_parser.add_argument(
        "--agent",
        default="claude",
        help="Agent adapter to use (default: claude)",
    )
    review_plan_parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace directory (default: <repo>/.osca)",
    )
    review_plan_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would run without executing",
    )
    review_plan_parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="Timeout in seconds for the agent process",
    )
    review_plan_parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing review-plan.md",
    )

    # review-run
    review_run_parser = subparsers.add_parser(
        "review-run",
        help="Execute review remediation from a reviewed plan",
    )
    review_run_parser.add_argument(
        "--agent",
        default="claude",
        help="Agent adapter to use (default: claude)",
    )
    review_run_parser.add_argument(
        "--workspace",
        default=None,
        help="Workspace directory (default: <repo>/.osca)",
    )
    review_run_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would run without executing",
    )
    review_run_parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="Timeout in seconds for the agent process",
    )

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """Main entry point for osca CLI."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return e.code

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "start":
        return _cmd_start(args)
    elif args.command == "plan":
        return _cmd_plan(args)
    elif args.command == "status":
        return _cmd_status(args)
    elif args.command == "run":
        return _cmd_run(args)
    elif args.command == "verify":
        return _cmd_verify(args)
    elif args.command == "review-sync":
        return _cmd_review_sync(args)
    elif args.command == "review-plan":
        return _cmd_review_plan(args)
    elif args.command == "review-run":
        return _cmd_review_run(args)

    print(f"Unknown command: {args.command}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
