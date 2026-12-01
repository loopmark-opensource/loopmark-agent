"""Guardrails that keep CI from running untrusted code with write access or secrets."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = sorted((Path(__file__).resolve().parent.parent / ".github" / "workflows").glob("*.yml"))
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")

# Workflows on these events run with a write token / secrets even for fork PRs and comments.
PRIVILEGED_EVENTS = {"pull_request_target", "issue_comment", "workflow_run"}

# Attacker-controlled text that must never be pasted into a shell command.
UNTRUSTED_EXPR = re.compile(
    r"\$\{\{\s*github\.(event\.(issue|pull_request|comment|review|review_comment|discussion|head_commit|commits)"
    r"[\w.\[\]*]*\.(title|body|head_ref|ref|label|name|email|message|login)|head_ref)\s*\}\}"
)


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _triggers(data: dict) -> set[str]:
    on = data.get(True, data.get("on"))  # PyYAML reads the `on:` key as True
    if isinstance(on, str):
        return {on}
    return set(on or [])


def _steps(data: dict):
    for job in data["jobs"].values():
        yield from job.get("steps", [])


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_workflow_declares_token_permissions(path):
    assert "permissions" in _load(path), f"{path.name}: add a top-level `permissions:` block"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_actions_are_pinned_to_commit_sha(path):
    for step in _steps(_load(path)):
        uses = step.get("uses")
        if uses and not uses.startswith(("./", "docker://")):
            assert PINNED.match(uses), f"{path.name}: pin `{uses}` to a full commit SHA (Dependabot keeps it current)"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_privileged_workflows_never_run_pr_code(path):
    data = _load(path)
    if not _triggers(data) & PRIVILEGED_EVENTS:
        pytest.skip("not a privileged trigger")
    text = path.read_text(encoding="utf-8")
    assert not any(str(s.get("uses", "")).startswith("actions/checkout") for s in _steps(data)), (
        f"{path.name}: privileged workflows must not check out code"
    )
    assert "pull_request.head" not in text and "github.head_ref" not in text, f"{path.name}: references PR head"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_untrusted_text_in_shell_commands(path):
    for step in _steps(_load(path)):
        run = step.get("run", "")
        match = UNTRUSTED_EXPR.search(run)
        assert not match, f"{path.name}: pass `{match.group(0)}` through `env:` instead of inlining it in `run:`"


def test_untrusted_expression_pattern():
    assert UNTRUSTED_EXPR.search("echo ${{ github.event.pull_request.title }}")
    assert UNTRUSTED_EXPR.search("git checkout ${{ github.head_ref }}")
    assert UNTRUSTED_EXPR.search("echo ${{ github.event.comment.body }}")
    assert not UNTRUSTED_EXPR.search("echo ${{ github.repository }} ${{ github.event.pull_request.number }}")
