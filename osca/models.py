"""Data models for OSCA state and results."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class TargetType(str, Enum):
    """Type of GitHub target."""

    ISSUE = "issue"
    PR = "pull_request"


class LifecycleStatus(str, Enum):
    """Lifecycle state of an OSCA task."""

    READY = "ready"
    RUNNING = "running"
    PLANNED = "planned"
    COMPLETED = "completed"
    FAILED = "failed"
    VERIFIED = "verified"


class ExecutionMode(str, Enum):
    """Execution mode for agent adapters."""

    PLAN = "plan"
    IMPLEMENT = "implement"


class AgentStatus(str, Enum):
    """Outcome status of an agent run."""

    COMPLETED = "completed"
    FAILED = "failed"
    DRY_RUN = "dry_run"


@dataclass
class URLTarget:
    """Parsed GitHub URL components."""

    owner: str
    repo: str
    number: int
    target_type: TargetType
    url: str

    @property
    def full_repo(self) -> str:
        return f"{self.owner}/{self.repo}"


@dataclass
class TargetMetadata:
    """Metadata about a GitHub issue or PR."""

    number: int
    title: str
    url: str
    author: str
    body: str
    state: str
    repository: str
    # PR-only fields (empty/None for issues)
    base_ref: str = ""
    head_ref: str = ""


@dataclass
class AgentResult:
    """Result of an agent execution, returned by adapters."""

    agent_name: str
    status: AgentStatus
    exit_code: Optional[int] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    duration_seconds: float = 0.0
    stdout: str = ""
    stderr: str = ""
    changed_files: list[str] = field(default_factory=list)
    command_description: str = ""


@dataclass
class RunRecord:
    """Record of a single agent execution."""

    agent_name: str
    status: AgentStatus
    exit_code: Optional[int] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    duration_seconds: float = 0.0
    stdout_file: Optional[str] = None
    stderr_file: Optional[str] = None
    changed_files: list[str] = field(default_factory=list)
    command_description: str = ""


class CommandClassification(str, Enum):
    """Per-command verification classification."""

    PASSED = "passed"
    CANDIDATE_FAILED = "candidate_failed"
    BASELINE_FAILED = "baseline_failed"
    BOTH_FAILED_SAME = "both_failed_same"
    BOTH_FAILED_DIFFERENT = "both_failed_different"
    NOT_RUN = "not_run"


class OverallClassification(str, Enum):
    """Overall verification classification.

    Precedence (highest wins):
    candidate_failed > inconclusive > baseline_failed > passed > not_run
    """

    PASSED = "passed"
    CANDIDATE_FAILED = "candidate_failed"
    BASELINE_FAILED = "baseline_failed"
    INCONCLUSIVE = "inconclusive"
    NOT_RUN = "not_run"


@dataclass
class CommandSummary:
    """Per-command verification summary."""

    name: str
    argv: list[str]
    classification: CommandClassification
    candidate_exit_code: Optional[int] = None
    candidate_duration: float = 0.0
    candidate_log_path: Optional[str] = None
    baseline_exit_code: Optional[int] = None
    baseline_duration: float = 0.0
    baseline_log_path: Optional[str] = None
    candidate_status: str = "unknown"
    baseline_status: str = "unknown"


@dataclass
class VerificationRecord:
    """Record of a verification run."""

    overall: OverallClassification
    timestamp: str
    report_path: str
    config_path: str
    candidate_head: str
    base_ref: str
    base_commit: str
    merge_base: str
    dirty: bool
    target_repository: str = ""
    target_url: str = ""
    target_title: str = ""
    target_number: Optional[int] = None
    commands: list[CommandSummary] = field(default_factory=list)


@dataclass
class OSCAState:
    """Persistent state for an OSCA workspace."""

    target: TargetMetadata
    target_type: TargetType
    repo_path: str
    workspace: str
    task_path: str
    lifecycle: LifecycleStatus = LifecycleStatus.READY
    selected_agent: str = ""
    last_run: Optional[RunRecord] = None
    plan_path: Optional[str] = None
    last_plan: Optional[RunRecord] = None
    last_verification: Optional[VerificationRecord] = None
    last_review_sync: Optional["LastReviewSync"] = None
    # Phase 5: review-plan / review-run state (dedicated, not overloading plan/run)
    review_plan_path: Optional[str] = None
    review_plan_binding: Optional["ReviewPlanBinding"] = None
    last_review_plan: Optional[RunRecord] = None
    last_review_run: Optional[RunRecord] = None

    def _run_record_to_dict(self, record: RunRecord) -> dict:
        """Serialize a RunRecord to a JSON-safe dict."""
        return {
            "agent_name": record.agent_name,
            "status": record.status.value,
            "exit_code": record.exit_code,
            "started_at": record.started_at,
            "completed_at": record.completed_at,
            "duration_seconds": record.duration_seconds,
            "stdout_file": record.stdout_file,
            "stderr_file": record.stderr_file,
            "changed_files": record.changed_files,
            "command_description": record.command_description,
        }

    @staticmethod
    def _command_summary_to_dict(cs: CommandSummary) -> dict:
        """Serialize a CommandSummary to a JSON-safe dict."""
        return {
            "name": cs.name,
            "argv": cs.argv,
            "classification": cs.classification.value,
            "candidate_exit_code": cs.candidate_exit_code,
            "candidate_duration": cs.candidate_duration,
            "candidate_log_path": cs.candidate_log_path,
            "baseline_exit_code": cs.baseline_exit_code,
            "baseline_duration": cs.baseline_duration,
            "baseline_log_path": cs.baseline_log_path,
            "candidate_status": cs.candidate_status,
            "baseline_status": cs.baseline_status,
        }

    @staticmethod
    def _command_summary_from_dict(data: dict) -> CommandSummary:
        """Deserialize a CommandSummary from a dict."""
        return CommandSummary(
            name=data["name"],
            argv=data["argv"],
            classification=CommandClassification(data["classification"]),
            candidate_exit_code=data.get("candidate_exit_code"),
            candidate_duration=data.get("candidate_duration", 0.0),
            candidate_log_path=data.get("candidate_log_path"),
            baseline_exit_code=data.get("baseline_exit_code"),
            baseline_duration=data.get("baseline_duration", 0.0),
            baseline_log_path=data.get("baseline_log_path"),
            candidate_status=data.get("candidate_status", "unknown"),
            baseline_status=data.get("baseline_status", "unknown"),
        )

    @staticmethod
    def _verification_record_to_dict(record: VerificationRecord) -> dict:
        """Serialize a VerificationRecord to a JSON-safe dict."""
        return {
            "overall": record.overall.value,
            "timestamp": record.timestamp,
            "report_path": record.report_path,
            "config_path": record.config_path,
            "candidate_head": record.candidate_head,
            "base_ref": record.base_ref,
            "base_commit": record.base_commit,
            "merge_base": record.merge_base,
            "dirty": record.dirty,
            "target_repository": record.target_repository,
            "target_url": record.target_url,
            "target_title": record.target_title,
            "target_number": record.target_number,
            "commands": [
                OSCAState._command_summary_to_dict(c)
                for c in record.commands
            ],
        }

    @staticmethod
    def _verification_record_from_dict(data: dict) -> VerificationRecord:
        """Deserialize a VerificationRecord from a dict."""
        return VerificationRecord(
            overall=OverallClassification(data["overall"]),
            timestamp=data["timestamp"],
            report_path=data["report_path"],
            config_path=data["config_path"],
            candidate_head=data["candidate_head"],
            base_ref=data["base_ref"],
            base_commit=data["base_commit"],
            merge_base=data["merge_base"],
            dirty=data.get("dirty", False),
            target_repository=data.get("target_repository", ""),
            target_url=data.get("target_url", ""),
            target_title=data.get("target_title", ""),
            target_number=data.get("target_number"),
            commands=[
                OSCAState._command_summary_from_dict(c)
                for c in data.get("commands", [])
            ],
        )

    def to_dict(self) -> dict:
        """Serialize to a JSON-safe dict."""
        d: dict = {
            "target": {
                "number": self.target.number,
                "title": self.target.title,
                "url": self.target.url,
                "author": self.target.author,
                "body": self.target.body,
                "state": self.target.state,
                "repository": self.target.repository,
                "base_ref": self.target.base_ref,
                "head_ref": self.target.head_ref,
            },
            "target_type": self.target_type.value,
            "repo_path": self.repo_path,
            "workspace": self.workspace,
            "task_path": self.task_path,
            "lifecycle": self.lifecycle.value,
            "selected_agent": self.selected_agent,
        }
        if self.last_run is not None:
            d["last_run"] = self._run_record_to_dict(self.last_run)
        if self.plan_path is not None:
            d["plan_path"] = self.plan_path
        if self.last_plan is not None:
            d["last_plan"] = self._run_record_to_dict(self.last_plan)
        if self.last_verification is not None:
            d["last_verification"] = self._verification_record_to_dict(
                self.last_verification
            )
        if self.last_review_sync is not None:
            d["last_review_sync"] = self.last_review_sync.to_dict()
        if self.review_plan_path is not None:
            d["review_plan_path"] = self.review_plan_path
        if self.review_plan_binding is not None:
            d["review_plan_binding"] = self.review_plan_binding.to_dict()
        if self.last_review_plan is not None:
            d["last_review_plan"] = self._run_record_to_dict(self.last_review_plan)
        if self.last_review_run is not None:
            d["last_review_run"] = self._run_record_to_dict(self.last_review_run)
        return d

    @staticmethod
    def _run_record_from_dict(data: dict) -> RunRecord:
        """Deserialize a RunRecord from a dict."""
        return RunRecord(
            agent_name=data["agent_name"],
            status=AgentStatus(data["status"]),
            exit_code=data.get("exit_code"),
            started_at=data.get("started_at"),
            completed_at=data.get("completed_at"),
            duration_seconds=data.get("duration_seconds", 0.0),
            stdout_file=data.get("stdout_file"),
            stderr_file=data.get("stderr_file"),
            changed_files=data.get("changed_files", []),
            command_description=data.get("command_description", ""),
        )

    @classmethod
    def from_dict(cls, data: dict) -> OSCAState:
        """Deserialize from a dict. Raises ValueError on invalid state.

        Backward compatible: old state files without plan_path/last_plan
        are loaded with those fields set to None.
        """
        try:
            target_data = data["target"]
            target = TargetMetadata(
                number=target_data["number"],
                title=target_data["title"],
                url=target_data["url"],
                author=target_data["author"],
                body=target_data.get("body", ""),
                state=target_data.get("state", ""),
                repository=target_data["repository"],
                base_ref=target_data.get("base_ref", ""),
                head_ref=target_data.get("head_ref", ""),
            )
            last_run = None
            if "last_run" in data and data["last_run"] is not None:
                last_run = cls._run_record_from_dict(data["last_run"])
            last_plan = None
            if "last_plan" in data and data["last_plan"] is not None:
                last_plan = cls._run_record_from_dict(data["last_plan"])
            last_verification = None
            if "last_verification" in data and data["last_verification"] is not None:
                last_verification = cls._verification_record_from_dict(
                    data["last_verification"]
                )
            last_review_sync = None
            if "last_review_sync" in data and data["last_review_sync"] is not None:
                from osca.review.models import LastReviewSync
                last_review_sync = LastReviewSync.from_dict(data["last_review_sync"])
            review_plan_binding = None
            if "review_plan_binding" in data and data["review_plan_binding"] is not None:
                from osca.review.models import ReviewPlanBinding
                review_plan_binding = ReviewPlanBinding.from_dict(data["review_plan_binding"])
            last_review_plan = None
            if "last_review_plan" in data and data["last_review_plan"] is not None:
                last_review_plan = cls._run_record_from_dict(data["last_review_plan"])
            last_review_run = None
            if "last_review_run" in data and data["last_review_run"] is not None:
                last_review_run = cls._run_record_from_dict(data["last_review_run"])
            return cls(
                target=target,
                target_type=TargetType(data["target_type"]),
                repo_path=data["repo_path"],
                workspace=data["workspace"],
                task_path=data["task_path"],
                lifecycle=LifecycleStatus(data["lifecycle"]),
                selected_agent=data.get("selected_agent", ""),
                last_run=last_run,
                plan_path=data.get("plan_path"),
                last_plan=last_plan,
                last_verification=last_verification,
                last_review_sync=last_review_sync,
                review_plan_path=data.get("review_plan_path"),
                review_plan_binding=review_plan_binding,
                last_review_plan=last_review_plan,
                last_review_run=last_review_run,
            )
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Invalid state data: {e}") from e
