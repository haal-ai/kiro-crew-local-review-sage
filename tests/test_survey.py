#!/usr/bin/env python3
"""Tests for the repo SURVEY in backend/scope.py.

``survey_repo`` / ``survey_folder`` probe a repo (or a folder of repos) and
report, per scope (working/staged/branch), whether it has anything to review —
count-only, never building a full diff. The UI uses this to offer ONLY repos +
scopes that actually have content, instead of letting the user pick a repo and
then hitting "No uncommitted changes".

Each test builds REAL temporary git repos with ``git init`` under the project
worktree's ``.pytest_tmp`` (pytest's ``tmp_path`` resolves inside
``$KIROCREW_SCRATCH`` where ``git init`` is refused in this sandbox). No network.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backend import scope  # noqa: E402


@pytest.fixture
def workdir():
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="survey_", dir=base)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _run(repo: str, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True, env=env)


def _init_repo(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    _run(path, "init", "-q")
    _run(path, "config", "user.name", "Test Author")
    _run(path, "config", "user.email", "test@example.com")
    _run(path, "config", "commit.gpgsign", "false")
    return path


def _commit(repo: str, filename: str, content: str, message: str) -> None:
    with open(os.path.join(repo, filename), "w", encoding="utf-8") as fh:
        fh.write(content)
    _run(repo, "add", filename)
    _run(repo, "commit", "-q", "-m", message)


def _write(repo: str, filename: str, content: str) -> None:
    with open(os.path.join(repo, filename), "w", encoding="utf-8") as fh:
        fh.write(content)


# ---------------------------------------------------------------------------
# working scope
# ---------------------------------------------------------------------------

def test_clean_single_branch_repo_is_not_reviewable(workdir):
    """A clean repo on its only branch has nothing to review in any scope."""
    repo = _init_repo(os.path.join(workdir, "clean"))
    _commit(repo, "a.txt", "a\n", "init")
    _run(repo, "branch", "-M", "master")

    s = scope.survey_repo(repo)
    assert s["is_repo"] is True
    assert s["reviewable"] is False
    assert s["recommended"] is None
    assert s["scopes"]["working"]["available"] is False
    assert s["scopes"]["working"]["count"] == 0
    # single branch -> branch scope not available, with the one-branch reason
    assert s["scopes"]["branch"]["available"] is False


def test_uncommitted_changes_make_working_available(workdir):
    """A tracked file edited but not committed -> working scope available."""
    repo = _init_repo(os.path.join(workdir, "dirty"))
    _commit(repo, "a.txt", "a\n", "init")
    _run(repo, "branch", "-M", "master")
    _write(repo, "a.txt", "a\nb\n")  # modify tracked file, do not commit

    s = scope.survey_repo(repo)
    w = s["scopes"]["working"]
    assert w["available"] is True
    assert w["count"] == 1
    assert w["unit"] == "file"
    assert s["reviewable"] is True
    # working is the only available scope here -> it is the recommendation
    assert s["recommended"] == "working"


# ---------------------------------------------------------------------------
# branch scope + recommendation ordering
# ---------------------------------------------------------------------------

def test_feature_branch_ahead_of_main_recommends_branch(workdir):
    """Feature branch with commits ahead of main -> branch scope available and
    recommended (deepest available wins over working/staged)."""
    repo = _init_repo(os.path.join(workdir, "feat"))
    _commit(repo, "README.md", "hi\n", "init")
    _run(repo, "branch", "-M", "main")
    _run(repo, "checkout", "-q", "-b", "feature/x")
    _commit(repo, "feat.txt", "x\n", "add feature")

    s = scope.survey_repo(repo)
    b = s["scopes"]["branch"]
    assert b["available"] is True
    assert b["base"] == "main"
    assert b["count"] == 1
    assert s["recommended"] == "branch"


def test_non_wellknown_base_resolves_when_single_reachable(workdir):
    """A feature branch cut from a single non-well-known base, with a commit
    ahead -> detect_base resolves that base cleanly (merge-base reachable), so
    the branch scope is available with a concrete base and count."""
    repo = _init_repo(os.path.join(workdir, "amb"))
    _commit(repo, "a.txt", "a\n", "first")
    _run(repo, "branch", "-M", "dev-x")
    _run(repo, "branch", "feature")          # no checkout -b -> no fork reflog
    _run(repo, "checkout", "-q", "feature")
    _commit(repo, "b.txt", "b\n", "work on feature")  # a commit ahead of dev-x

    s = scope.survey_repo(repo)
    b = s["scopes"]["branch"]
    assert b["available"] is True
    assert b["base"] == "dev-x"
    assert b["count"] == 1
    assert s["reviewable"] is True
    assert s["recommended"] == "branch"


def test_ambiguous_base_flagged_for_picker(workdir):
    """On main with a sibling branch ahead of it (no upstream), detect_base
    cannot single out a base -> branch scope is flagged ambiguous_base with a
    candidate list, so the UI offers a base picker rather than a dead end."""
    repo = _init_repo(os.path.join(workdir, "amb2"))
    _commit(repo, "README.md", "hi\n", "init")
    _run(repo, "branch", "-M", "main")
    _run(repo, "checkout", "-q", "-b", "feature")
    _commit(repo, "f.txt", "f\n", "feature work")   # feature is ahead of main
    _run(repo, "checkout", "-q", "main")            # HEAD back on main

    s = scope.survey_repo(repo)
    b = s["scopes"]["branch"]
    assert b["available"] is True
    assert b["ambiguous_base"] is True
    assert "feature" in b["candidates"]
    assert s["reviewable"] is True


# ---------------------------------------------------------------------------
# non-repo + folder survey
# ---------------------------------------------------------------------------

def test_non_repo_path(workdir):
    # A path that does not exist is unambiguously not a git worktree. (A plain
    # dir CREATED under this project's own worktree would inherit the parent
    # repo via ``git rev-parse --is-inside-work-tree`` — correct behavior, but
    # not a clean "non-repo" fixture.)
    missing = os.path.join(workdir, "does-not-exist")
    s = scope.survey_repo(missing)
    assert s["is_repo"] is False
    assert s["reviewable"] is False
    assert s["scopes"] == {}


def test_survey_folder_splits_reviewable_and_empty(workdir):
    parent = os.path.join(workdir, "parent")
    os.makedirs(parent, exist_ok=True)

    clean = _init_repo(os.path.join(parent, "clean"))
    _commit(clean, "a.txt", "a\n", "init")
    _run(clean, "branch", "-M", "master")

    dirty = _init_repo(os.path.join(parent, "dirty"))
    _commit(dirty, "a.txt", "a\n", "init")
    _run(dirty, "branch", "-M", "master")
    _write(dirty, "a.txt", "a\nchanged\n")

    out = scope.survey_folder(parent)
    assert "dirty" in out["reviewable"]
    assert "clean" in out["empty"]
    # repos are sorted by name
    names = [r["name"] for r in out["repos"]]
    assert names == sorted(names, key=str.lower)


def test_survey_folder_bad_parent_raises():
    with pytest.raises(scope.ScopeError):
        scope.survey_folder("/no/such/folder/at/all")
