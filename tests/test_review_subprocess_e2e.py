"""Black-box review-sync test using a local fake gh executable."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from osca.models import LifecycleStatus, OSCAState, TargetMetadata, TargetType
from osca.state import save_state


@pytest.mark.skipif(sys.platform != "win32", reason="Windows fake gh.cmd test")
def test_review_sync_cli_with_fake_gh_and_no_network(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    workspace = repo / ".osca"
    save_state(OSCAState(
        target=TargetMetadata(
            number=7, title="Original", url="https://github.com/owner/repo/pull/7",
            author="dev", body="", state="OPEN", repository="owner/repo",
            base_ref="main", head_ref="feature",
        ),
        target_type=TargetType.PR, repo_path=str(repo), workspace=str(workspace),
        task_path=str(workspace / "task.md"), lifecycle=LifecycleStatus.COMPLETED,
    ))

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_script = bin_dir / "fake_gh.py"
    fake_script.write_text(
        """import json, sys
args = sys.argv[1:]
if args[:2] == ['auth', 'status']:
    raise SystemExit(0)
if args[:3] == ['pr', 'view', '7']:
    print(json.dumps({
        'number': 7, 'title': 'Remote PR',
        'url': 'https://github.com/owner/repo/pull/7', 'state': 'OPEN',
        'isDraft': False, 'reviewDecision': 'CHANGES_REQUESTED',
        'mergeStateStatus': 'BLOCKED', 'baseRefName': 'main',
        'headRefName': 'feature', 'headRefOid': 'abc123',
        'author': {'login': 'dev'}, 'updatedAt': '2026-01-01'}))
    raise SystemExit(0)
if args[:3] == ['pr', 'checks', '7']:
    print(json.dumps([{
        'name': 'CI', 'state': 'PENDING', 'bucket': 'pending',
        'workflow': 'tests', 'link': 'https://example.com/ci',
        'description': 'waiting', 'startedAt': None, 'completedAt': None}]))
    raise SystemExit(8)
if args[:2] == ['api', 'graphql']:
    print(json.dumps({'data': {'repository': {'pullRequest': {
        'reviewThreads': {
            'pageInfo': {'hasNextPage': False, 'endCursor': None},
            'nodes': [{
                'isResolved': False, 'isOutdated': False, 'path': 'src/app.py',
                'line': 4, 'originalLine': 3, 'diffSide': 'RIGHT',
                'comments': {
                    'pageInfo': {'hasNextPage': False, 'endCursor': None},
                    'nodes': [{
                        'id': 'C1', 'url': 'https://example.com/comment',
                        'body': 'Please fix this', 'createdAt': '2026-01-01',
                        'updatedAt': '2026-01-01',
                        'author': {'login': 'reviewer'}, 'replyTo': None}]}}]}}}}}))
    raise SystemExit(0)
print('unexpected args: ' + repr(args), file=sys.stderr)
raise SystemExit(2)
""",
        encoding="utf-8",
    )
    gh_cmd = bin_dir / "gh.cmd"
    gh_cmd.write_text(
        f'@"{sys.executable}" "{fake_script}" %*\r\n', encoding="ascii"
    )

    env = os.environ.copy()
    env["OSCA_GH_COMMAND"] = str(gh_cmd)
    result = subprocess.run(
        [
            sys.executable, "-m", "osca", "review-sync",
            "--workspace", str(workspace),
        ],
        cwd=repo, env=env, capture_output=True, text=True, timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "1 pending" in result.stdout
    assert "1 actionable" in result.stdout
    state = json.loads((workspace / "state.json").read_text(encoding="utf-8"))
    assert state["lifecycle"] == "completed"
    assert state["last_review_sync"]["checks_pending"] == 1
    assert state["last_review_sync"]["threads_actionable"] == 1
    report = (workspace / "review.md").read_text(encoding="utf-8")
    assert "CHANGES\\_REQUESTED" in report
    assert "Please fix this" in report
