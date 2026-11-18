#!/usr/bin/env python3
"""Tests for the decision step: the AI-drafted Conventional Commit message
(/commit-message), the findings-aware commit gate, and the /commit route.

No kiro-cli / ACP runtime is ever needed:
  * commit-message drafting is driven by a FAKE review_pool whose dispatcher
    returns canned JSON, so parse + validation + fallback are assertable offline.
  * /commit acts on a REAL temporary git repo (git-init'd under the source tree,
    not the sandbox scratch dir), so the commit, the untracked-file exclusion,
    the hash-drift 409, the detached-HEAD refusal and a failing pre-commit hook
    are all real git behaviour, not mocked.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backend import routes, scope  # noqa: E402


# ---------------------------------------------------------------------------
# temp git repo — under the source tree (sandbox refuses git init in scratch)
# ---------------------------------------------------------------------------

def _git(repo: str, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True, env=env)


def _git_out(repo: str, *args: str) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    return subprocess.run(["git", "-C", repo, *args], check=True,
                          capture_output=True, text=True, env=env).stdout


@pytest.fixture
def git_repo():
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="tcd_", dir=base)
    _git(d, "init", "-q")
    _git(d, "config", "user.name", "Test Author")
    _git(d, "config", "user.email", "test@example.com")
    _git(d, "config", "commit.gpgsign", "false")
    # Ensure a stable default branch name even on old git.
    _git(d, "checkout", "-q", "-B", "main")
    with open(os.path.join(d, "src.py"), "w") as fh:
        fh.write("a = 1\nb = 2\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "init")
    yield d
    import shutil
    shutil.rmtree(d, ignore_errors=True)


def _make_dirty(repo: str) -> None:
    """Introduce a tracked, uncommitted change (a working-tree diff)."""
    with open(os.path.join(repo, "src.py"), "a") as fh:
        fh.write("c = 3\n")


# ---------------------------------------------------------------------------
# fake review_pool — dispatcher returns canned commit-message JSON
# ---------------------------------------------------------------------------

def _make_fake_review_pool(responder, *, preflight=""):
    import types
    mod = types.SimpleNamespace()

    class _P:
        async def begin_batch(self): pass
        async def end_batch(self): pass
    pool = _P()

    def runtime_preflight():
        return preflight

    def get_pool():
        return pool

    def make_sync_dispatch(loop, p, default_timeout=0):
        def dispatch(task, timeout=0, on_activity=None, keep_session_key=None,
                     model=None, on_session=None):
            resp = responder(task, model)
            if isinstance(resp, Exception):
                raise resp
            return {"ok": True, "output": resp, "error": ""}
        return dispatch

    mod.runtime_preflight = runtime_preflight
    mod.get_pool = get_pool
    mod.make_sync_dispatch = make_sync_dispatch
    return mod


# ---------------------------------------------------------------------------
# request stub + async runner
# ---------------------------------------------------------------------------

class _Req:
    def __init__(self, body=None, query=None, user="u"):
        self._body = body or {}
        self.query = query or {}
        self._user = user

    def get(self, k, default=None):
        return {"user": self._user}.get(k, default)

    async def json(self):
        return self._body


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ---------------------------------------------------------------------------
# type list
# ---------------------------------------------------------------------------

def test_commit_types_list():
    assert routes.COMMIT_TYPES[:2] == ("feat", "fix")
    for t in ("chore", "docs", "refactor", "test", "perf", "build", "ci",
              "style", "revert"):
        assert t in routes.COMMIT_TYPES
    assert len(routes.COMMIT_TYPES) == 11


# ---------------------------------------------------------------------------
# header validation
# ---------------------------------------------------------------------------

def test_validate_accepts_conventional_header():
    ok, _ = routes.validate_commit_header("feat(api): add pagination")
    assert ok
    ok, _ = routes.validate_commit_header("fix: handle empty diff")
    assert ok
    ok, _ = routes.validate_commit_header("feat(ui)!: drop legacy flag")
    assert ok


def test_validate_rejects_bad_type():
    ok, reason = routes.validate_commit_header("wip: something")
    assert not ok and "not allowed" in reason


def test_validate_rejects_over_72():
    subj = "x" * 80
    ok, reason = routes.validate_commit_header("feat: " + subj)
    assert not ok and "72" in reason


def test_validate_rejects_trailing_period():
    ok, reason = routes.validate_commit_header("fix: correct the thing.")
    assert not ok and "period" in reason


def test_validate_rejects_non_imperative():
    ok, reason = routes.validate_commit_header("feat: added pagination")
    assert not ok and "imperative" in reason
    ok, reason = routes.validate_commit_header("fix: fixing the bug")
    assert not ok and "imperative" in reason


def test_validate_rejects_non_conventional_shape():
    ok, _ = routes.validate_commit_header("just a plain message")
    assert not ok


def test_compose_strips_trailing_period_and_adds_bang():
    h = routes.compose_commit_header("feat", "api", "add thing.", True)
    assert h == "feat(api)!: add thing"


# ---------------------------------------------------------------------------
# parse reply + fallback
# ---------------------------------------------------------------------------

def test_parse_valid_reply():
    reply = json.dumps({"type": "feat", "scope": "api", "subject": "add pagination",
                        "body": "why", "breaking": False})
    out = routes._parse_commit_reply(reply, ["api/routes.py"])
    assert out["fallback"] is False
    assert out["header"] == "feat(api): add pagination"
    # The body is now COMPLETED: the model's body plus the review-result line
    # (bug 3 — a commit message is always a full message, never a bare header).
    assert out["body"].startswith("why")
    assert "Reviewed with Local Review Sage:" in out["body"]


def test_parse_reply_tolerates_prose_around_json():
    reply = ("Here is your message:\n```json\n"
             + json.dumps({"type": "fix", "subject": "handle empty input"})
             + "\n```\nHope that helps!")
    out = routes._parse_commit_reply(reply, ["x.py"])
    assert out["fallback"] is False
    assert out["header"] == "fix: handle empty input"


def test_parse_invalid_subject_falls_back():
    # A non-imperative subject fails validation -> deterministic fallback.
    reply = json.dumps({"type": "feat", "subject": "added a feature."})
    out = routes._parse_commit_reply(reply, ["src/app.py"])
    assert out["fallback"] is True
    assert "invalid_reason" in out
    ok, _ = routes.validate_commit_header(out["header"])
    assert ok  # the fallback is always itself valid


def test_parse_unparseable_falls_back_with_raw():
    reply = "I could not do that, sorry."
    out = routes._parse_commit_reply(reply, ["src/app.py"])
    assert out["fallback"] is True
    assert out["raw"] == reply
    ok, _ = routes.validate_commit_header(out["header"])
    assert ok


def test_fallback_type_from_paths():
    # tests-only -> test
    out = routes._fallback_commit(["tests/test_x.py", "tests/test_y.py"])
    assert out["type"] == "test"
    # docs-only -> docs
    out = routes._fallback_commit(["docs/guide.md", "README.md"])
    assert out["type"] == "docs"
    # mixed / code -> chore
    out = routes._fallback_commit(["src/app.py", "tests/test_x.py"])
    assert out["type"] == "chore"


# ---------------------------------------------------------------------------
# /commit-message handler with the fake pool
# ---------------------------------------------------------------------------

def test_commit_message_handler_drafts(monkeypatch, git_repo):
    _make_dirty(git_repo)
    fake = _make_fake_review_pool(
        lambda t, m: json.dumps({"type": "feat", "scope": "core",
                                 "subject": "add the c constant", "body": "",
                                 "breaking": False}))
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    resp = _run(routes._handle_commit_message(
        _Req(body={"repo": git_repo}), None))
    assert resp.status == 200
    data = json.loads(resp.body.decode())
    assert data["header"] == "feat(core): add the c constant"
    assert data["fallback"] is False
    assert data["types"] == list(routes.COMMIT_TYPES)
    # The reviewed diff hash is returned so /commit can be checked against it.
    assert data["diff_hash"] == scope.working_diff_hash(git_repo)


def test_commit_message_handler_empty_tree_refused(monkeypatch, git_repo):
    fake = _make_fake_review_pool(lambda t, m: "{}")
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    resp = _run(routes._handle_commit_message(
        _Req(body={"repo": git_repo}), None))  # clean tree
    assert resp.status == 400


def test_commit_message_handler_unauthorized(git_repo):
    resp = _run(routes._handle_commit_message(
        _Req(body={"repo": git_repo}, user=None), None))
    assert resp.status == 401


# ---------------------------------------------------------------------------
# /commit — happy path, untracked excluded, hash mismatch, detached, gate, hook
# ---------------------------------------------------------------------------

def test_commit_happy_path_returns_sha(monkeypatch, git_repo):
    _make_dirty(git_repo)
    reviewed = scope.working_diff_hash(git_repo)
    monkeypatch.setattr(routes, "load_config", lambda: {})  # no parent -> no containment
    resp = _run(routes._handle_commit(_Req(body={
        "repo": git_repo, "message": "feat: add the c constant",
        "reviewed_diff_hash": reviewed}), None))
    assert resp.status == 200
    data = json.loads(resp.body.decode())
    assert data["ok"] is True
    assert data["sha"] and len(data["sha"]) >= 7
    assert data["header"] == "feat: add the c constant"
    # working tree is now clean (the tracked change was committed)
    assert scope.working_diff(git_repo).strip() == ""


def test_commit_excludes_untracked_files(monkeypatch, git_repo):
    _make_dirty(git_repo)  # tracked change to src.py
    # An untracked file must NOT be swept into `git commit -a`.
    with open(os.path.join(git_repo, "untracked.txt"), "w") as fh:
        fh.write("do not commit me\n")
    reviewed = scope.working_diff_hash(git_repo)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    resp = _run(routes._handle_commit(_Req(body={
        "repo": git_repo, "message": "fix: bump the constant",
        "reviewed_diff_hash": reviewed}), None))
    assert resp.status == 200
    # untracked.txt is still untracked after the commit
    status = _git_out(git_repo, "status", "--porcelain")
    assert "untracked.txt" in status
    assert "?? untracked.txt" in status


def test_commit_hash_mismatch_is_409(monkeypatch, git_repo):
    _make_dirty(git_repo)
    stale = "0" * 64  # a hash that cannot match the current working diff
    monkeypatch.setattr(routes, "load_config", lambda: {})
    resp = _run(routes._handle_commit(_Req(body={
        "repo": git_repo, "message": "feat: add the c constant",
        "reviewed_diff_hash": stale}), None))
    assert resp.status == 409
    data = json.loads(resp.body.decode())
    assert "re-run review" in data["error"]
    # nothing was committed
    assert scope.working_diff(git_repo).strip() != ""


def test_commit_detached_head_refused(monkeypatch, git_repo):
    _make_dirty(git_repo)
    reviewed = scope.working_diff_hash(git_repo)
    # Detach HEAD onto the current commit.
    head_sha = _git_out(git_repo, "rev-parse", "HEAD").strip()
    _git(git_repo, "checkout", "-q", "--detach", head_sha)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    resp = _run(routes._handle_commit(_Req(body={
        "repo": git_repo, "message": "feat: add the c constant",
        "reviewed_diff_hash": reviewed}), None))
    assert resp.status == 409
    data = json.loads(resp.body.decode())
    assert "detached" in data["error"].lower()


def test_commit_open_findings_gate(monkeypatch, git_repo):
    _make_dirty(git_repo)
    reviewed = scope.working_diff_hash(git_repo)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    # Register a job with one ACCEPTED red finding (no triage map -> red accepted
    # by default), so the gate must block a commit unless allow_open_findings.
    job = {"job_id": "gatejob", "findings": [
        {"severity": "red", "file": "src.py", "line": 1, "headline": "bug"}],
        "triage": {}}
    routes._JOBS["gatejob"] = job
    try:
        # blocked without allow
        resp = _run(routes._handle_commit(_Req(body={
            "repo": git_repo, "message": "feat: add the c constant",
            "reviewed_diff_hash": reviewed, "job_id": "gatejob"}), None))
        assert resp.status == 400
        assert "critical/major" in json.loads(resp.body.decode())["error"]
        assert scope.working_diff(git_repo).strip() != ""  # not committed
        # allowed with allow_open_findings
        resp = _run(routes._handle_commit(_Req(body={
            "repo": git_repo, "message": "feat: add the c constant",
            "reviewed_diff_hash": reviewed, "job_id": "gatejob",
            "allow_open_findings": True}), None))
        assert resp.status == 200
        assert json.loads(resp.body.decode())["ok"] is True
        # the commit was recorded on the job
        assert routes._JOBS["gatejob"].get("committed", {}).get("sha")
    finally:
        routes._JOBS.pop("gatejob", None)


def test_commit_rejected_findings_do_not_gate(monkeypatch, git_repo):
    _make_dirty(git_repo)
    reviewed = scope.working_diff_hash(git_repo)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    # A red finding that is REJECTED in the triage map must NOT block the commit.
    key = "src.py:1:bug#0"
    job = {"job_id": "rejjob", "findings": [
        {"severity": "red", "file": "src.py", "line": 1, "headline": "bug"}],
        "triage": {key: False}}
    routes._JOBS["rejjob"] = job
    try:
        resp = _run(routes._handle_commit(_Req(body={
            "repo": git_repo, "message": "feat: add the c constant",
            "reviewed_diff_hash": reviewed, "job_id": "rejjob"}), None))
        assert resp.status == 200
    finally:
        routes._JOBS.pop("rejjob", None)


def test_commit_invalid_message_refused(monkeypatch, git_repo):
    _make_dirty(git_repo)
    reviewed = scope.working_diff_hash(git_repo)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    resp = _run(routes._handle_commit(_Req(body={
        "repo": git_repo, "message": "wip: whatever",
        "reviewed_diff_hash": reviewed}), None))
    assert resp.status == 400
    assert "invalid commit message" in json.loads(resp.body.decode())["error"]


def test_commit_hook_failure_surfaced(monkeypatch, git_repo):
    _make_dirty(git_repo)
    reviewed = scope.working_diff_hash(git_repo)
    # Install a pre-commit hook that always fails with a distinctive message.
    hooks = os.path.join(git_repo, ".git", "hooks")
    os.makedirs(hooks, exist_ok=True)
    hook = os.path.join(hooks, "pre-commit")
    with open(hook, "w") as fh:
        fh.write("#!/bin/sh\necho 'HOOK-SAYS-NO' >&2\nexit 1\n")
    os.chmod(hook, 0o755)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    resp = _run(routes._handle_commit(_Req(body={
        "repo": git_repo, "message": "feat: add the c constant",
        "reviewed_diff_hash": reviewed}), None))
    assert resp.status == 422
    assert "HOOK-SAYS-NO" in json.loads(resp.body.decode())["error"]
    # nothing committed (the change is still in the working tree)
    assert scope.working_diff(git_repo).strip() != ""


def test_commit_containment_refuses_outside_folder(monkeypatch, git_repo):
    _make_dirty(git_repo)
    reviewed = scope.working_diff_hash(git_repo)
    # Configure a parent folder that does NOT contain the repo -> 403.
    other = tempfile.mkdtemp(prefix="tcd_parent_",
                             dir=os.path.join(_REPO_ROOT, ".pytest_tmp"))
    try:
        monkeypatch.setattr(routes, "load_config", lambda: {"parent_folder": other})
        resp = _run(routes._handle_commit(_Req(body={
            "repo": git_repo, "message": "feat: add the c constant",
            "reviewed_diff_hash": reviewed}), None))
        assert resp.status == 403
    finally:
        import shutil
        shutil.rmtree(other, ignore_errors=True)


def test_commit_unauthorized(git_repo):
    resp = _run(routes._handle_commit(
        _Req(body={"repo": git_repo, "message": "feat: x",
                   "reviewed_diff_hash": "h"}, user=None), None))
    assert resp.status == 401


# ---------------------------------------------------------------------------
# scope helpers
# ---------------------------------------------------------------------------

def test_working_diff_and_hash(git_repo):
    assert scope.working_diff(git_repo).strip() == ""  # clean
    _make_dirty(git_repo)
    d = scope.working_diff(git_repo)
    assert "c = 3" in d
    assert scope.working_diff_hash(git_repo) == scope.diff_hash(d)


def test_recent_log_subjects(git_repo):
    subs = scope.recent_log_subjects(git_repo, 10)
    assert subs == ["init"]


def test_head_is_detached(git_repo):
    assert scope.head_is_detached(git_repo) is False
    head_sha = _git_out(git_repo, "rev-parse", "HEAD").strip()
    _git(git_repo, "checkout", "-q", "--detach", head_sha)
    assert scope.head_is_detached(git_repo) is True


def test_commit_all_runs_hooks_and_uses_arg_list(monkeypatch, git_repo):
    # Capture the exact git argv commit_all builds and assert it commits tracked
    # changes (-a) via a message file (-F) and passes NO hook-skipping flag, so
    # pre-commit / commit-msg hooks always run. This is the behavioural form of
    # the acceptance invariant, not a substring grep.
    _make_dirty(git_repo)
    seen = {}
    real_git = scope._git

    def spy(repo, *args, **kw):
        if args and args[0] == "commit":
            seen["argv"] = list(args)
        return real_git(repo, *args, **kw)

    monkeypatch.setattr(scope, "_git", spy)
    scope.commit_all(git_repo, "feat: add the c constant")
    argv = seen.get("argv")
    assert argv is not None
    assert argv[0] == "commit"
    assert "-a" in argv and "-F" in argv
    # No verify-skipping flag in any form.
    joined = " ".join(argv)
    assert "verify" not in joined
    assert "-n" not in argv
