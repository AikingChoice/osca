# OSCA - Open Source Contribution Agent

OSCA is a local-first orchestrator for open-source contribution work. It turns
a GitHub issue or pull request into a resumable workflow with a human-reviewed
plan before a coding agent can edit the repository.

Claude Code is the first adapter. OSCA's orchestration depends on a generic
agent interface so additional CLI coding agents can be added later.

## Current Workflow (Phase 5)

From a local Git repository:

```bash
osca start https://github.com/owner/repo/issues/123 --repo .
osca plan --agent claude
osca status
osca run --agent claude
osca verify --config osca.verify.toml
osca review-sync
osca review-plan --agent claude
# Review and edit .osca/review-plan.md
osca review-run --agent claude
```

The workflow is deliberately gated:

1. `start` reads GitHub metadata and creates `.osca/task.md` plus atomic JSON
   state. GitHub CLI failures fall back to URL-only metadata.
2. `plan` launches the selected agent in read-only planning mode and writes its
   Markdown output to `.osca/plan.md`.
3. You review or edit `plan.md`.
4. `run` refuses to start without a non-empty plan and sends both the task and
   reviewed plan to the implementation agent.
5. `verify` runs explicit checks on both the current candidate and an isolated
   checkout at its merge-base with the chosen base ref. It records whether a
   failure is candidate-only, inherited from the baseline, or inconclusive.
6. `review-sync` queries GitHub for PR checks and review threads, writes a
   structured Markdown worklist, and persists a compact summary to state. It
   never mutates GitHub or the repository.
7. `review-plan` lets a read-only agent inspect the current code and the
   untrusted review snapshot, then writes `.osca/review-plan.md`.
8. You review or edit the remediation plan. `review-run` refuses stale plans
   when the review snapshot or report has changed, and sends only the approved
   plan, never raw review comments, to the implementation agent.
9. `status` shows lifecycle, implementation and verification results, review
   snapshot, remediation binding, and log paths.

Use `--workspace <path>` when not running from the repository root. Both
`plan` and `run` support `--dry-run` and `--timeout <seconds>`. Regenerating an
existing plan requires `plan --force`; replacing an existing task requires
`start --force` and clears the stale plan.

Create `osca.verify.toml` in the repository root before verification:

```toml
[verify]
# base_ref = "upstream/main" # optional; --base takes precedence

[[verify.commands]]
name = "unit tests"
argv = ["python", "-m", "pytest", "-q"]
timeout_seconds = 600
```

Commands are argv arrays and run without a shell. OSCA does not guess project
commands or fetch Git refs. When the base cannot be inferred from local refs,
pass it explicitly with `--base upstream/main`.

## Safety Boundaries

- Issue and PR bodies are marked as untrusted requirements material.
- Claude planning uses `--permission-mode plan`.
- Claude implementation uses `--permission-mode acceptEdits`.
- Commit, push, PR creation, and GitHub comment commands are denied in the
  Claude adapter and forbidden by the execution contract.
- OSCA rejects a plan if the planning run introduces new Git working-tree
  changes.
- Dry runs launch no process and do not change lifecycle, plans, or logs.
- OSCA never commits, pushes, opens a PR, or posts a comment itself.
- Verification never resets, checks out, cleans, or stashes the candidate. Its
  baseline is a unique local shared clone at the exact merge-base.
- `review-sync` is strictly read-only: it queries GitHub but never posts
  comments, reviews, or status checks.
- Review remediation has a second human gate. Raw review comments are available
  to read-only planning, but implementation receives only `review-plan.md`.
- A review plan is cryptographically bound to the exact review report bytes and
  sync timestamp; changed evidence invalidates the plan.

The user remains responsible for reviewing changes and approving every
external action.

## Files

```text
<repo>/.osca/
  state.json       Resumable lifecycle state
  task.md          GitHub target and execution constraints
  plan.md          Agent-generated, user-editable implementation plan
  runs/            Timestamped planning and implementation stdout/stderr
  verification.md  Latest baseline-aware verification report
  review.md        Latest review-sync worklist
  review-plan.md   Human-reviewed remediation plan
  verify/runs/      Full candidate and baseline command logs
```

State and plan writes use atomic replacement. Failed planning keeps any
existing user-edited plan intact. Old Phase 1 state files remain readable.

## Installation

Python 3.11 or newer is required.

```bash
python -m pip install -e ".[dev]"
osca --help
```

The Claude adapter searches `OSCA_CLAUDE_COMMAND`, `claude`, `claude.cmd`, and
the configured Windows fallback. Set `OSCA_CLAUDE_COMMAND` to override it.
Set `OSCA_GH_COMMAND` to an explicit GitHub CLI executable when `gh` is not on
`PATH` or when testing against a controlled wrapper.

## Adding an Adapter

Implement `AgentAdapter` from `osca.agents.base`, supporting
`ExecutionMode.PLAN` and `ExecutionMode.IMPLEMENT`, then register the class in
`osca.agents`. Adapters return the common `AgentResult` model; the orchestrator
owns lifecycle and log persistence.

## Development

```bash
python -m pytest -q
```

Tests use fake adapters and do not require network access or launch Claude.

## Current Limitations

- A local clone must already exist; OSCA does not clone repositories.
- Planning quality depends on the selected coding agent and user review.
- Verification only evaluates commands explicitly listed by the user; a
  `baseline_failed` result is not proof that the candidate is correct.
- Base-ref resolution is local-only, so stale or missing remote refs must be
  refreshed by the user before running OSCA.
- The legacy PR verifier remains separate from the native workflow.
- `review-sync` does not fetch general conversation comments; only review
  threads with inline comments are captured.
- Review thread and comment pagination is capped at 100 items each; very large
  threads will fail clearly rather than silently truncating.
- State is local and is not synchronized across machines.

The legacy `pr_verifier` package is retained as a future verification module
and can still run with `python -m pr_verifier verify <pr-url>`.
