"""Main verification orchestration.

Coordinates config loading, git operations, command execution,
classification, report generation, and state updates.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from osca.models import (
    CommandClassification,
    CommandSummary,
    LifecycleStatus,
    OverallClassification,
    VerificationRecord,
)
from osca.state import load_state, save_state
from osca.verify.classifier import classify_command, classify_overall
from osca.verify.config import load_verify_config
from osca.verify.git import (
    GitError,
    compute_merge_base,
    create_baseline,
    cleanup_baseline,
    get_head_sha,
    is_dirty,
    resolve_base_ref,
    validate_repo,
)
from osca.verify.report import generate_report, write_report_atomic
from osca.verify.runner import CommandResult, run_commands


class VerifyError(Exception):
    """Raised on verification setup/config errors."""


def _log_dir(workspace: Path, run_id: str) -> Path:
    """Return the log directory for a verification run."""
    d = workspace / "verify" / "runs" / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_filename(name: str) -> str:
    """Convert a command name to a filesystem-safe filename."""
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name)


def _persist_command_logs(
    log_dir: Path,
    cmd_name: str,
    candidate: CommandResult,
    baseline: CommandResult,
) -> tuple[str, str]:
    """Persist stdout/stderr for candidate and baseline, return log paths."""
    safe = _safe_filename(cmd_name)

    cand_dir = log_dir / "candidate"
    cand_dir.mkdir(parents=True, exist_ok=True)
    cand_stdout = cand_dir / f"{safe}_stdout.txt"
    cand_stderr = cand_dir / f"{safe}_stderr.txt"
    cand_stdout.write_text(candidate.stdout, encoding="utf-8")
    cand_stderr.write_text(candidate.stderr, encoding="utf-8")

    base_dir = log_dir / "baseline"
    base_dir.mkdir(parents=True, exist_ok=True)
    base_stdout = base_dir / f"{safe}_stdout.txt"
    base_stderr = base_dir / f"{safe}_stderr.txt"
    base_stdout.write_text(baseline.stdout, encoding="utf-8")
    base_stderr.write_text(baseline.stderr, encoding="utf-8")

    # Return combined stdout+stderr paths (user can see both).
    cand_log = str((cand_dir / f"{safe}.log").resolve())
    base_log = str((base_dir / f"{safe}.log").resolve())

    # Write combined logs for easy reference.
    (cand_dir / f"{safe}.log").write_text(
        f"=== STDOUT ===\n{candidate.stdout}\n=== STDERR ===\n{candidate.stderr}",
        encoding="utf-8",
    )
    (base_dir / f"{safe}.log").write_text(
        f"=== STDOUT ===\n{baseline.stdout}\n=== STDERR ===\n{baseline.stderr}",
        encoding="utf-8",
    )

    return cand_log, base_log


def verify(
    workspace: str | Path,
    config_path: str | Path,
    base_ref_override: Optional[str] = None,
    output_path: Optional[str | Path] = None,
    keep_baseline: bool = False,
) -> VerificationRecord:
    """Run verification: candidate vs baseline, classify, report, update state.

    1. Load config (fail with example if missing).
    2. Validate repo and check lifecycle is not 'running'.
    3. Resolve base ref and compute merge-base.
    4. Create isolated baseline checkout.
    5. Run commands against candidate (current repo), then baseline.
    6. Classify each command and overall.
    7. Generate and write report.
    8. Update OSCA state with verification record.
    9. Clean up baseline unless --keep-baseline.

    Returns the VerificationRecord.
    Raises VerifyError on setup/config errors.
    Raises KeyboardInterrupt on Ctrl+C (state is persisted first).
    """
    ws = Path(workspace)

    # 1. Load config.
    config = load_verify_config(config_path)

    # 2. Load state and validate.
    try:
        state = load_state(ws)
    except FileNotFoundError:
        raise VerifyError(
            "No OSCA workspace found. Run 'osca start' first."
        )
    except ValueError as e:
        raise VerifyError(f"Invalid state: {e}")

    if state.lifecycle == LifecycleStatus.RUNNING:
        raise VerifyError(
            "Cannot verify while lifecycle is 'running'. "
            "Wait for the current operation to finish."
        )

    repo_path = Path(state.repo_path)

    # Validate git repo.
    try:
        validate_repo(repo_path)
    except GitError as e:
        raise VerifyError(f"Git validation failed: {e}")

    # 3. Resolve base ref and compute merge-base.
    target_base_ref = state.target.base_ref if state.target else ""
    target_repository = state.target.repository if state.target else ""

    try:
        base_ref_name, base_commit = resolve_base_ref(
            repo_path,
            cli_base=base_ref_override,
            config_base_ref=config.base_ref,
            target_base_ref=target_base_ref,
            target_repository=target_repository,
        )
    except GitError as e:
        raise VerifyError(f"Base ref resolution failed: {e}")

    candidate_head = get_head_sha(repo_path)
    dirty = is_dirty(repo_path, ignored_paths=[ws])

    try:
        merge_base = compute_merge_base(candidate_head, base_commit, repo_path)
    except GitError as e:
        raise VerifyError(f"Merge-base computation failed: {e}")

    # 4. Create isolated baseline.
    baselines_root = ws / "verify" / "baselines"
    baseline_dir = None

    try:
        baseline_dir = create_baseline(repo_path, merge_base, baselines_root)
    except GitError as e:
        raise VerifyError(f"Baseline creation failed: {e}")

    # Generate run ID and log directory.
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    log_dir = _log_dir(ws, run_id)

    # Default output path.
    if output_path is None:
        output_path = ws / "verification.md"
    output_path = Path(output_path)

    try:
        # 5. Run commands against candidate first, then baseline.
        candidate_results = run_commands(config.commands, repo_path)
        baseline_results = run_commands(config.commands, baseline_dir)

        # 6. Classify.
        command_summaries: list[CommandSummary] = []
        classifications: list[CommandClassification] = []

        for i, cmd_config in enumerate(config.commands):
            cand = candidate_results[i]
            base = baseline_results[i]

            # Persist logs.
            cand_log, base_log = _persist_command_logs(
                log_dir, f"{i + 1:03d}_{cmd_config.name}", cand, base
            )

            classification = classify_command(
                cand,
                base,
                candidate_repo_path=str(repo_path),
                baseline_repo_path=str(baseline_dir),
            )
            classifications.append(classification)

            command_summaries.append(CommandSummary(
                name=cmd_config.name,
                argv=cmd_config.argv,
                classification=classification,
                candidate_exit_code=cand.exit_code,
                candidate_duration=cand.duration_seconds,
                candidate_log_path=cand_log,
                baseline_exit_code=base.exit_code,
                baseline_duration=base.duration_seconds,
                baseline_log_path=base_log,
                candidate_status=cand.status.value,
                baseline_status=base.status.value,
            ))

        overall = classify_overall(classifications)

        # 7. Build record and write report.
        record = VerificationRecord(
            overall=overall,
            timestamp=datetime.now(timezone.utc).isoformat(),
            report_path=str(output_path.resolve()),
            config_path=str(Path(config_path).resolve()),
            candidate_head=candidate_head,
            base_ref=base_ref_name,
            base_commit=base_commit,
            merge_base=merge_base,
            dirty=dirty,
            target_repository=state.target.repository,
            target_url=state.target.url,
            target_title=state.target.title,
            target_number=state.target.number,
            commands=command_summaries,
        )

        report_content = generate_report(record)
        write_report_atomic(report_content, output_path)

        # 8. Update state.
        # Lifecycle is 'verified' only for overall 'passed' or 'baseline_failed',
        # otherwise 'failed'.
        if overall in (OverallClassification.PASSED, OverallClassification.BASELINE_FAILED):
            new_lifecycle = LifecycleStatus.VERIFIED
        else:
            new_lifecycle = LifecycleStatus.FAILED

        try:
            current_state = load_state(ws)
            current_state.last_verification = record
            current_state.lifecycle = new_lifecycle
            save_state(current_state)
        except Exception as exc:
            raise VerifyError(
                f"Verification completed, but state could not be saved: {exc}"
            ) from exc

        return record

    except KeyboardInterrupt:
        # Persist whatever we have before re-raising.
        # Build a partial record with what we know.
        partial_record = VerificationRecord(
            overall=OverallClassification.NOT_RUN,
            timestamp=datetime.now(timezone.utc).isoformat(),
            report_path=str(output_path.resolve()),
            config_path=str(Path(config_path).resolve()),
            candidate_head=candidate_head,
            base_ref=base_ref_name,
            base_commit=base_commit,
            merge_base=merge_base,
            dirty=dirty,
            target_repository=state.target.repository,
            target_url=state.target.url,
            target_title=state.target.title,
            target_number=state.target.number,
            commands=[],
        )
        try:
            write_report_atomic(generate_report(partial_record), output_path)
        except Exception:
            pass
        try:
            current_state = load_state(ws)
            current_state.last_verification = partial_record
            current_state.lifecycle = LifecycleStatus.FAILED
            save_state(current_state)
        except Exception:
            pass
        raise

    finally:
        # 9. Clean up baseline.
        if not keep_baseline and baseline_dir is not None:
            cleanup_baseline(baseline_dir, baselines_root)
