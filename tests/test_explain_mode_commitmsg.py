"""Regression tests for the three user-reported bugs:

1. Explain / commit-message crashed with
   "make_sync_dispatch.<locals>.dispatch() takes from 1 to 4 positional
   arguments but 5 were given" — the async runners called ``dispatch``
   POSITIONALLY with 5 args, which a stale/older review_pool whose dispatch is
   ``(task, timeout, on_activity, keep_session_key)`` cannot accept. Both must
   now route through ``_call_dispatch`` (keyword/signature-probed), so BOTH the
   old 4-arg signature AND the new one work.

2. "Whatever lens I choose it does the same review" — the panel was silently
   unavailable on the working scope. An EXPLICIT ``mode=panel`` must now run the
   panel on every scope (working included); the DEFAULT for working stays aspect.

3. "Propose a complete commit message" — the drafted message (AI and the
   deterministic fallback) must be a full message: a valid header, a blank line,
   a multi-line body (bullets), a review-result line, and a BREAKING CHANGE
   footer when flagged.

The reviewing is FAKED — a canned-response dispatcher, no ACP runtime. Temp git
repos are git-init'd under the source tree (.pytest_tmp, gitignored), never under
the sandbox scratch dir, and always with user.name/email set.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import types

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backend import routes, scope  # noqa: E402


# ---------------------------------------------------------------------------
# temp git repo (under the source tree; sandbox refuses git init in scratch)
# ---------------------------------------------------------------------------

def _git(repo: str, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True, env=env)


@pytest.fixture
def git_repo():
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="temc_", dir=base)
    _git(d, "init", "-q")
    _git(d, "config", "user.name", "Test Author")
    _git(d, "config", "user.email", "test@example.com")
    _git(d, "config", "commit.gpgsign", "false")
    _git(d, "checkout", "-q", "-B", "main")
    with open(os.path.join(d, "src.py"), "w") as fh:
        fh.write("a = 1\nb = 2\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "init")
    yield d
    import shutil
    shutil.rmtree(d, ignore_errors=True)


def _make_dirty(repo: str) -> None:
    with open(os.path.join(repo, "src.py"), "a") as fh:
        fh.write("c = 3\nd = 4\n")


# ---------------------------------------------------------------------------
# fake review_pool builders — one for each dispatch SIGNATURE
# ---------------------------------------------------------------------------

def _fake_pool_new_signature(responder, *, preflight=""):
    """A review_pool whose dispatch has the NEW signature
    ``(task, timeout, on_activity=None, keep_session_key=None, model=None,
    on_session=None)``. Records the calls it received."""
    mod = types.SimpleNamespace()
    calls: list[dict] = []

    class _P:
        async def begin_batch(self): pass
        async def end_batch(self): pass

    def make_sync_dispatch(loop, p, default_timeout=0):
        def dispatch(task, timeout=0, on_activity=None, keep_session_key=None,
                     model=None, on_session=None):
            calls.append({"task": task, "model": model})
            resp = responder(task, model)
            if isinstance(resp, Exception):
                raise resp
            return {"ok": True, "output": resp, "error": ""}
        return dispatch

    mod.runtime_preflight = lambda: preflight
    mod.get_pool = lambda: _P()
    mod.make_sync_dispatch = make_sync_dispatch
    mod._calls = calls
    return mod


def _fake_pool_old_signature(responder, *, preflight=""):
    """A review_pool whose dispatch has ONLY the OLD signature
    ``(task, timeout, on_activity=None, keep_session_key=None)`` — no ``model``,
    no ``on_session``. Passing a 5th positional arg here is exactly the crash the
    bug reported; _call_dispatch must therefore pass NOTHING it does not accept.
    """
    mod = types.SimpleNamespace()
    calls: list[dict] = []

    class _P:
        async def begin_batch(self): pass
        async def end_batch(self): pass

    def make_sync_dispatch(loop, p, default_timeout=0):
        def dispatch(task, timeout=0, on_activity=None, keep_session_key=None):
            calls.append({"task": task})
            resp = responder(task)
            if isinstance(resp, Exception):
                raise resp
            return {"ok": True, "output": resp, "error": ""}
        return dispatch

    mod.runtime_preflight = lambda: preflight
    mod.get_pool = lambda: _P()
    mod.make_sync_dispatch = make_sync_dispatch
    mod._calls = calls
    return mod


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


# ===========================================================================
# Bug 1 — dispatch arity: explain works with BOTH dispatch signatures
# ===========================================================================

_FINDING = {"severity": "red", "dimension": "Security", "headline": "SQLi",
            "file": "src.py", "line": 2, "observation": "concat",
            "consequence": "injection", "suggestion": "parameterize",
            "snippet": "q = ..."}


def test_explain_works_with_new_dispatch_signature(monkeypatch):
    fake = _fake_pool_new_signature(lambda task, model: "Plain explanation here.")
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    out = routes.run_explain({"repo": "/x", "repo_name": "x"}, _FINDING)
    assert out["ok"] is True
    assert out["answer"] == "Plain explanation here."
    assert fake._calls  # dispatch was actually called


def test_explain_works_with_old_dispatch_signature(monkeypatch):
    # The OLD 4-arg dispatch (no model / on_session). A positional 5-arg call
    # would raise TypeError here — the bug. _call_dispatch must pass only what it
    # accepts, so this succeeds.
    fake = _fake_pool_old_signature(lambda task: "Old-sig explanation.")
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    out = routes.run_explain({"repo": "/x", "repo_name": "x"}, _FINDING)
    assert out["ok"] is True
    assert out["answer"] == "Old-sig explanation."


def test_explain_no_arity_crash_message(monkeypatch):
    # Explicitly assert the reported crash string never surfaces.
    fake = _fake_pool_old_signature(lambda task: "ok")
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    out = routes.run_explain({"repo": "/x", "repo_name": "x"}, _FINDING)
    assert "positional argument" not in (out.get("error") or "")
    assert out["ok"] is True


def test_explain_handler_end_to_end(monkeypatch):
    fake = _fake_pool_new_signature(lambda task, model: "Answer.")
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    req = _Req(body={"repo": "/x", "finding": _FINDING})
    resp = _run(routes._handle_explain(req, None))
    assert resp.status == 200
    payload = json.loads(resp.body.decode())
    assert payload["ok"] is True and payload["answer"] == "Answer."


# ===========================================================================
# Bug 1 — commit-message works with BOTH dispatch signatures
# ===========================================================================

_GOOD_COMMIT_JSON = json.dumps({
    "type": "feat", "scope": "api", "subject": "add pagination",
    "body": "- src.py: add limit/offset params\n"
            "Reviewed with Local Review Sage: 0 findings",
    "breaking": False,
})


def test_commit_message_works_with_new_dispatch_signature(monkeypatch):
    fake = _fake_pool_new_signature(lambda task, model: _GOOD_COMMIT_JSON)
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    out = routes.run_commit_message("x", "/x", "diff --git a/src.py b/src.py\n",
                                    "0 findings", ["init"])
    assert out["fallback"] is False
    assert out["type"] == "feat" and out["subject"] == "add pagination"


def test_commit_message_works_with_old_dispatch_signature(monkeypatch):
    # The OLD 4-arg dispatch — the commit-message async runner previously passed
    # (task, timeout, None, None, None), 5 positional args, crashing here.
    fake = _fake_pool_old_signature(lambda task: _GOOD_COMMIT_JSON)
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    out = routes.run_commit_message("x", "/x", "diff --git a/src.py b/src.py\n",
                                    "0 findings", ["init"])
    assert out["fallback"] is False
    assert out["type"] == "feat"
    assert "positional argument" not in (out.get("error") or "")


# ===========================================================================
# Bug 2 — the chosen mode actually runs on every scope
# ===========================================================================

def test_working_defaults_to_aspect():
    mode, lanes = routes.lanes_for_mode("working", "", routes.DEFAULT_CONFIG)
    assert mode == "aspect"
    # The working aspect set = the two aspect lanes + the working-tree lens.
    assert [l["id"] for l in lanes] == ["correctness", "security", "wip-hygiene"]


def test_working_explicit_panel_runs_panel():
    mode, lanes = routes.lanes_for_mode("working", "panel", routes.DEFAULT_CONFIG)
    assert mode == "panel"
    assert lanes and all("lens" in l for l in lanes)


def test_panel_scopes_include_working():
    assert set(routes.PANEL_SCOPES) == {"working", "staged", "branch"}


def test_run_reports_requested_and_effective_mode(monkeypatch, git_repo):
    # A working-scope run that explicitly asks for the panel must RUN the panel
    # and report requested_mode == effective_mode == panel.
    _make_dirty(git_repo)
    fake = _fake_pool_new_signature(
        lambda task, model: json.dumps({"findings": [], "counts": {"red": 0, "yellow": 0}}))
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: dict(routes.DEFAULT_CONFIG))
    req = _Req(body={"repo": git_repo, "scope": "working", "mode": "panel"})
    resp = _run(routes._handle_run_post(req, None))
    payload = json.loads(resp.body.decode())
    assert payload["requested_mode"] == "panel"
    assert payload["effective_mode"] == "panel"
    assert payload["mode"] == "panel"
    # The lanes returned are the working panel set (cross-model lens lanes plus
    # the working-tree lens), not the working aspect lanes.
    ids = [l["id"] for l in payload["lanes"]]
    assert ids == ["claude-discovery", "gpt-review", "wip-hygiene"]


def test_run_default_working_is_aspect(monkeypatch, git_repo):
    _make_dirty(git_repo)
    fake = _fake_pool_new_signature(
        lambda task, model: json.dumps({"findings": [], "counts": {"red": 0, "yellow": 0}}))
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: dict(routes.DEFAULT_CONFIG))
    req = _Req(body={"repo": git_repo, "scope": "working"})  # no mode
    resp = _run(routes._handle_run_post(req, None))
    payload = json.loads(resp.body.decode())
    assert payload["effective_mode"] == "aspect"
    assert payload["requested_mode"] == ""  # nothing explicit was asked
    assert len(payload["lanes"]) == 3  # 2 working aspect lanes + wip-hygiene


# ===========================================================================
# Bug 3 — a complete commit message (AI draft AND deterministic fallback)
# ===========================================================================

def _assert_complete(draft: dict):
    """A complete draft: valid header, non-empty multi-line body, a review line,
    and (header + blank line + body) composing a full message."""
    ok, reason = routes.validate_commit_header(draft["header"])
    assert ok, reason
    body = draft["body"]
    assert body.strip(), "body must not be empty"
    assert "\n" in body, "body must be multi-line"
    assert "Reviewed with Local Review Sage:" in body, "body must carry the review line"
    # The full message the UI commits is header + blank line + body.
    full = draft["header"] + "\n\n" + body
    lines = full.splitlines()
    assert lines[1] == "", "there must be a blank line after the header"
    assert len(lines) >= 3, "header + blank + at least one body line"


def test_ai_draft_is_complete(monkeypatch):
    reply = json.dumps({
        "type": "feat", "scope": "backend", "subject": "add pagination",
        "body": "- routes.py: add limit/offset params\n"
                "- scope.py: paginate the query\n"
                "Reviewed with Local Review Sage: 0 findings",
        "breaking": False,
    })
    fake = _fake_pool_new_signature(lambda task, model: reply)
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    draft = routes.run_commit_message(
        "x", "/x",
        "diff --git a/routes.py b/routes.py\n+x\ndiff --git a/scope.py b/scope.py\n+y\n",
        "0 findings", ["init"])
    assert draft["fallback"] is False
    _assert_complete(draft)


def test_ai_draft_missing_review_line_is_completed(monkeypatch):
    # The model forgot the review line — _complete_body must append it so the
    # guarantee holds regardless of the model's discipline.
    reply = json.dumps({
        "type": "fix", "subject": "handle empty diff",
        "body": "- scope.py: guard the empty case",
        "breaking": False,
    })
    fake = _fake_pool_new_signature(lambda task, model: reply)
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    draft = routes.run_commit_message("x", "/x", "diff --git a/scope.py b/scope.py\n-x\n",
                                      "2 accepted finding(s): 1 critical, 1 major open",
                                      ["init"])
    assert "Reviewed with Local Review Sage:" in draft["body"]
    _assert_complete(draft)


def test_ai_draft_breaking_gets_footer(monkeypatch):
    reply = json.dumps({
        "type": "feat", "subject": "drop legacy flag",
        "body": "- config.py: remove the flag\n"
                "Reviewed with Local Review Sage: 0 findings",
        "breaking": True,
    })
    fake = _fake_pool_new_signature(lambda task, model: reply)
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    draft = routes.run_commit_message("x", "/x", "diff --git a/config.py b/config.py\n-f\n",
                                      "0 findings", ["init"])
    assert draft["breaking"] is True
    assert draft["header"].startswith("feat!") or "!" in draft["header"].split(":")[0]
    assert "BREAKING CHANGE:" in draft["body"]
    _assert_complete(draft)


def test_fallback_is_complete_not_a_one_liner(monkeypatch):
    # An unusable model reply -> deterministic fallback, which must STILL be a
    # full message (header + bullets with +/- counts + review line), never bare.
    fake = _fake_pool_new_signature(lambda task, model: "sorry, I cannot do that")
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    diff = ("diff --git a/src.py b/src.py\n"
            "--- a/src.py\n+++ b/src.py\n@@\n+c = 3\n+d = 4\n-old = 1\n")
    draft = routes.run_commit_message("x", "/x", diff, "0 findings", ["init"])
    assert draft["fallback"] is True
    _assert_complete(draft)
    # The bullet carries the +/- line counts parsed from the diff.
    assert "src.py: +2/-1" in draft["body"]


def test_fallback_direct_complete_and_breaking():
    # _fallback_commit called directly (runtime unavailable path) is complete.
    diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@\n+x\n"
            "diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n@@\n+y\n-z\n")
    fb = routes._fallback_commit(["a.py", "b.py"], "0 findings", diff=diff,
                                 breaking=True)
    _assert_complete(fb)
    assert "BREAKING CHANGE:" in fb["body"]
    assert "a.py: +1/-0" in fb["body"]
    assert "b.py: +1/-1" in fb["body"]


def test_review_line_uses_findings_summary():
    assert routes._review_line("3 accepted finding(s): 1 critical, 2 major open") \
        == "Reviewed with Local Review Sage: 3 accepted finding(s): 1 critical, 2 major open"
    assert routes._review_line("") == "Reviewed with Local Review Sage: 0 findings"
    assert routes._review_line("no findings") == "Reviewed with Local Review Sage: 0 findings"


def test_commit_message_handler_returns_full_body(monkeypatch, git_repo):
    # End-to-end through the HTTP handler on a real dirty repo: the drafted body
    # is complete and the diff_hash is attached.
    _make_dirty(git_repo)
    reply = json.dumps({
        "type": "chore", "subject": "tweak src",
        "body": "- src.py: add two constants\n"
                "Reviewed with Local Review Sage: 0 findings",
        "breaking": False,
    })
    fake = _fake_pool_new_signature(lambda task, model: reply)
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: dict(routes.DEFAULT_CONFIG))
    req = _Req(body={"repo": git_repo, "findings_summary": "0 findings"})
    resp = _run(routes._handle_commit_message(req, None))
    assert resp.status == 200
    draft = json.loads(resp.body.decode())
    _assert_complete(draft)
    assert draft["diff_hash"]
    assert draft["types"] == list(routes.COMMIT_TYPES)
