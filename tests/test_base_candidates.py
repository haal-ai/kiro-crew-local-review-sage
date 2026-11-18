#!/usr/bin/env python3
"""Tests for base-branch detection and candidate listing in backend/scope.py.

Each test builds a REAL temporary git repo with ``git init`` (git user
name/email set locally so commits succeed), then exercises ``detect_base`` /
``list_branches`` / ``build_scope`` against it. No network, no GitHub.

Covers the branch-scope dead-end bug: when a repo has no well-known base
(main/master/develop/trunk), no upstream and no reflog "Created from",
``detect_base`` must raise ``AmbiguousBase`` with a NON-EMPTY candidate list
(the full branch list) — never an empty one — and a genuinely single-branch
repo must raise a plain ``ScopeError`` with a clear one-branch message.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

import pytest

# Make ``backend.scope`` importable when run from the repo root or tests/.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backend import scope  # noqa: E402


# ---------------------------------------------------------------------------
# temp repos — created UNDER the source repo tree, never under the KiroCrew
# scratch dir. pytest's ``tmp_path`` resolves inside ``$KIROCREW_SCRATCH`` in
# this sandbox, where ``git init`` is refused ("Operation not permitted"); git
# has no trouble with a nested dir inside the project worktree, so we make our
# own temp root there and clean it up.
# ---------------------------------------------------------------------------

@pytest.fixture
def workdir():
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="repo_", dir=base)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _run(repo: str, *args: str) -> None:
    """Run a git command in ``repo`` (arg list, no shell); raise on failure."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True, env=env)


def _init_repo(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    _run(path, "init", "-q")
    # Deterministic identity + default branch config so commits don't depend on
    # the host's global git config.
    _run(path, "config", "user.name", "Test Author")
    _run(path, "config", "user.email", "test@example.com")
    _run(path, "config", "commit.gpgsign", "false")
    return path


def _commit(repo: str, filename: str, content: str, message: str) -> None:
    with open(os.path.join(repo, filename), "w", encoding="utf-8") as fh:
        fh.write(content)
    _run(repo, "add", filename)
    _run(repo, "commit", "-q", "-m", message)


def _current(repo: str) -> str:
    return scope.current_branch(repo)


# ---------------------------------------------------------------------------
# (a) main + feature branch -> detect_base returns main
# ---------------------------------------------------------------------------

def test_detect_base_main_plus_feature(workdir):
    repo = _init_repo(os.path.join(workdir, "repo_a"))
    # Force the initial branch to be 'main' regardless of host git defaults.
    _commit(repo, "README.md", "hello\n", "initial")
    _run(repo, "branch", "-M", "main")
    # Cut a feature branch off main and add a commit.
    _run(repo, "checkout", "-q", "-b", "feature/x")
    _commit(repo, "feat.txt", "feature\n", "add feature")

    assert _current(repo) == "feature/x"
    assert scope.detect_base(repo) == "main"


# ---------------------------------------------------------------------------
# (b) non-well-known branch names only, no upstream -> AmbiguousBase, non-empty
# ---------------------------------------------------------------------------

def test_detect_base_ambiguous_non_empty_candidates(workdir):
    repo = _init_repo(os.path.join(workdir, "repo_b"))
    _commit(repo, "a.txt", "a\n", "first")
    # Rename the initial branch to a non-well-known name.
    _run(repo, "branch", "-M", "dev-x")
    # Create a sibling branch WITHOUT checkout -b (so no "branch: Created from"
    # reflog entry is written) and switch onto it. The current branch 'feature'
    # thus has no upstream, no well-known base, and no reflog fork point — so
    # detection reaches the ambiguous fallback, which must still offer 'dev-x'.
    _run(repo, "branch", "feature")
    _run(repo, "checkout", "-q", "feature")
    _commit(repo, "b.txt", "b\n", "second")
    # Scrub any reflog so the (d) "Created from" path cannot resolve a base.
    _run(repo, "reflog", "expire", "--expire=now", "--all")

    with pytest.raises(scope.AmbiguousBase) as ei:
        scope.detect_base(repo)
    cands = ei.value.candidates
    assert cands, "candidate list must not be empty when a second branch exists"
    assert "dev-x" in cands
    # The current branch itself must never be offered as its own base.
    assert "feature" not in cands
    assert ei.value.branch == "feature"


def test_list_branches_excludes_current_and_head(workdir):
    repo = _init_repo(os.path.join(workdir, "repo_b2"))
    _commit(repo, "a.txt", "a\n", "first")
    _run(repo, "branch", "-M", "dev-x")
    _run(repo, "branch", "release-1")
    _run(repo, "checkout", "-q", "-b", "feature")

    branches = scope.list_branches(repo)
    assert "dev-x" in branches
    assert "release-1" in branches
    assert "feature" not in branches  # current branch excluded


# ---------------------------------------------------------------------------
# (c) single-branch repo -> ScopeError with the one-branch message
# ---------------------------------------------------------------------------

def test_detect_base_single_branch_scope_error(workdir):
    repo = _init_repo(os.path.join(workdir, "repo_c"))
    _commit(repo, "only.txt", "only\n", "only commit")
    _run(repo, "branch", "-M", "solo")

    assert scope.list_branches(repo) == []
    with pytest.raises(scope.ScopeError) as ei:
        scope.detect_base(repo)
    # Must be the plain one-branch ScopeError, NOT an AmbiguousBase.
    assert not isinstance(ei.value, scope.AmbiguousBase)
    assert "only one branch" in str(ei.value)
    assert "solo" in str(ei.value)


# ---------------------------------------------------------------------------
# (d) explicit base honoured
# ---------------------------------------------------------------------------

def test_detect_base_explicit_honoured(workdir):
    repo = _init_repo(os.path.join(workdir, "repo_d"))
    _commit(repo, "a.txt", "a\n", "first")
    _run(repo, "branch", "-M", "dev-x")
    _run(repo, "checkout", "-q", "-b", "feature")
    _commit(repo, "b.txt", "b\n", "second")

    # Explicit existing ref is returned verbatim, short-circuiting detection.
    assert scope.detect_base(repo, explicit="dev-x") == "dev-x"
    # A non-existent explicit base is a ScopeError.
    with pytest.raises(scope.ScopeError):
        scope.detect_base(repo, explicit="no-such-branch")


# ---------------------------------------------------------------------------
# build_scope: on the base branch -> clear "you are on the base branch" error
# ---------------------------------------------------------------------------

def test_build_scope_on_base_branch_is_clear_error(workdir):
    repo = _init_repo(os.path.join(workdir, "repo_e"))
    _commit(repo, "README.md", "hello\n", "initial")
    _run(repo, "branch", "-M", "main")
    # A second branch exists so main is not the only branch, but HEAD is ON main
    # so an explicit base=main would equal HEAD.
    _run(repo, "branch", "other")

    with pytest.raises(scope.ScopeError) as ei:
        scope.build_scope(repo, "branch", base="main")
    assert "on the base branch" in str(ei.value)


def test_build_scope_branch_produces_diff(workdir):
    repo = _init_repo(os.path.join(workdir, "repo_f"))
    _commit(repo, "README.md", "hello\n", "initial")
    _run(repo, "branch", "-M", "main")
    _run(repo, "checkout", "-q", "-b", "feature/y")
    _commit(repo, "new.py", "print('x')\n", "add new.py")

    rec = scope.build_scope(repo, "branch")
    assert rec["base"] == "main"
    assert rec["scope_name"] == "branch"
    paths = [f["path"] for f in rec["files"]]
    assert "new.py" in paths
    assert rec["diff"].strip() != ""


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
