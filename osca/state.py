"""State persistence with atomic writes and lifecycle management."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from osca.models import (
    LifecycleStatus,
    OSCAState,
    RunRecord,
    TargetMetadata,
    TargetType,
)


def state_file_path(workspace: str | Path) -> Path:
    """Return the path to state.json within a workspace."""
    return Path(workspace) / "state.json"


def save_state(state: OSCAState) -> None:
    """Persist state atomically to <workspace>/state.json.

    Uses a temp-file-rename strategy so readers never see a partial file.
    """
    ws = Path(state.workspace)
    ws.mkdir(parents=True, exist_ok=True)
    target_path = state_file_path(ws)

    # Write to a temp file in the same directory, then rename.
    fd, tmp_path = tempfile.mkstemp(
        suffix=".tmp",
        prefix=".state_",
        dir=str(ws),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state.to_dict(), f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, str(target_path))
    except BaseException:
        # Clean up temp file on failure.
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_state(workspace: str | Path) -> OSCAState:
    """Load state from a workspace directory.

    Raises FileNotFoundError if state.json does not exist.
    Raises ValueError if the state file is invalid.
    """
    path = state_file_path(workspace)
    if not path.exists():
        raise FileNotFoundError(
            f"No OSCA state found at {path}. Run 'osca start' first."
        )
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ValueError(f"Corrupt state file at {path}: {e}") from e

    return OSCAState.from_dict(data)


def state_exists(workspace: str | Path) -> bool:
    """Check whether a valid state file exists in the workspace."""
    return state_file_path(workspace).exists()


def update_lifecycle(
    workspace: str | Path,
    lifecycle: LifecycleStatus,
    last_run: Optional[RunRecord] = None,
    last_plan: Optional[RunRecord] = None,
    plan_path: Optional[str] = None,
) -> OSCAState:
    """Load state, update lifecycle (and optionally last_run/last_plan), and save.

    Returns the updated state.
    """
    state = load_state(workspace)
    state.lifecycle = lifecycle
    if last_run is not None:
        state.last_run = last_run
    if last_plan is not None:
        state.last_plan = last_plan
    if plan_path is not None:
        state.plan_path = plan_path
    save_state(state)
    return state
