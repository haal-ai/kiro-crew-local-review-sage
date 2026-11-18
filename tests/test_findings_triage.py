#!/usr/bin/env python3
"""Tests for the findings-triage backend: the read-only code viewer (/file),
the single-finding explainer (/explain), and that NDJSON / fix-plan builders
consume exactly the (accepted-only) findings handed to them.

No kiro-cli / ACP runtime is ever needed:
  * /file reads a REAL temporary git repo (git-init'd under the source tree, not
    under the sandbox scratch dir) and asserts path containment.
  * /explain is driven by a FAKE review_pool whose dispatcher records the model
    and returns canned prose, so model routing, the untrusted-data fence, and
    follow-up history replay are all assertable offline.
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

from backend import routes  # noqa: E402


# ---------------------------------------------------------------------------
# temp git repo — under the source tree (sandbox refuses git init in scratch)
# ---------------------------------------------------------------------------

def _git(repo: str, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True, env=env)


@pytest.fixture
def git_repo():
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="trg_", dir=base)
    _git(d, "init", "-q")
    _git(d, "config", "user.name", "Test Author")
    _git(d, "config", "user.email", "test@example.com")
    _git(d, "config", "commit.gpgsign", "false")
    # A file with numbered lines so the viewer window is easy to assert.
    lines = "\n".join(f"line {n}" for n in range(1, 41)) + "\n"
    with open(os.path.join(d, "src.py"), "w") as fh:
        fh.write(lines)
    os.makedirs(os.path.join(d, "pkg"), exist_ok=True)
    with open(os.path.join(d, "pkg", "mod.py"), "w") as fh:
        fh.write("a = 1\nb = 2\nc = 3\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "init")
    yield d
    import shutil
    shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# fake review_pool — dispatcher records the model, returns canned prose
# ---------------------------------------------------------------------------

class _FakePool:
    def __init__(self):
        self.begin_calls = 0
        self.end_calls = 0

    async def begin_batch(self):
        self.begin_calls += 1

    async def end_batch(self):
        self.end_calls += 1


def _make_fake_review_pool(responder, *, preflight="", dispatched=None):
    import types
    mod = types.SimpleNamespace()
    pool = _FakePool()

    def runtime_preflight():
        return preflight

    def get_pool():
        return pool

    def make_sync_dispatch(loop, p, default_timeout=0):
        def dispatch(task, timeout=0, on_activity=None, keep_session_key=None,
                     model=None):
            if dispatched is not None:
                dispatched.append({"task": task, "model": model})
            resp = responder(task, model)
            if isinstance(resp, Exception):
                raise resp
            return {"ok": True, "output": resp, "error": ""}
        return dispatch

    mod.runtime_preflight = runtime_preflight
    mod.get_pool = get_pool
    mod.make_sync_dispatch = make_sync_dispatch
    mod._pool = pool
    return mod


# ---------------------------------------------------------------------------
# read_file_window / _resolve_within_repo — path containment
# ---------------------------------------------------------------------------

def test_file_valid_returns_window_around_line(git_repo):
    win = routes.read_file_window(git_repo, "src.py", line=20, context=3)
    assert win["line"] == 20
    assert win["start"] == 17 and win["end"] == 23
    assert win["total"] == 40
    texts = {ln["n"]: ln["text"] for ln in win["lines"]}
    assert texts[20] == "line 20"
    # exactly one highlighted line, and it is the focus line
    hits = [ln["n"] for ln in win["lines"] if ln["hit"]]
    assert hits == [20]


def test_file_context_clamped_at_edges(git_repo):
    win = routes.read_file_window(git_repo, "src.py", line=1, context=15)
    assert win["start"] == 1  # cannot go below 1
    assert win["end"] == 16


def test_file_rejects_parent_traversal(git_repo):
    # Refused either as a containment escape (ValueError) or, when the resolved
    # ../target does not exist, as not-found — both are refusals (the handler
    # maps them to 400 / 404 respectively).
    with pytest.raises((ValueError, FileNotFoundError)):
        routes.read_file_window(git_repo, "../escape.txt", line=1)


def test_file_rejects_parent_traversal_to_existing_file(git_repo):
    # A ../ target that DOES exist (a sibling of the repo) must still be refused
    # by the containment check, not read.
    sibling = os.path.join(os.path.dirname(git_repo), "sibling_secret.txt")
    with open(sibling, "w") as fh:
        fh.write("secret\n")
    try:
        with pytest.raises(ValueError):
            routes.read_file_window(git_repo, "../sibling_secret.txt", line=1)
    finally:
        os.unlink(sibling)


def test_file_rejects_absolute_path_outside_repo(git_repo):
    # A leading '/' is stripped and re-joined under the repo, so an absolute
    # path to /etc/passwd resolves to <repo>/etc/passwd which does not exist.
    with pytest.raises((ValueError, FileNotFoundError)):
        routes.read_file_window(git_repo, "/etc/passwd", line=1)


def test_file_rejects_symlink_escape(git_repo):
    # A symlink inside the repo whose real target is outside must be refused:
    # resolve() collapses the link before the containment check.
    outside_dir = tempfile.mkdtemp(prefix="outside_", dir=os.path.dirname(git_repo))
    outside = os.path.join(outside_dir, "secret.txt")
    with open(outside, "w") as fh:
        fh.write("secret outside the repo\n")
    link = os.path.join(git_repo, "link.txt")
    os.symlink(outside, link)
    try:
        with pytest.raises(ValueError):
            routes.read_file_window(git_repo, "link.txt", line=1)
    finally:
        import shutil
        shutil.rmtree(outside_dir, ignore_errors=True)


def test_file_rejects_binary(git_repo):
    with open(os.path.join(git_repo, "blob.bin"), "wb") as fh:
        fh.write(b"\x00\x01\x02\x03BIN\x00")
    with pytest.raises(ValueError):
        routes.read_file_window(git_repo, "blob.bin", line=1)


def test_file_rejects_oversized(git_repo, monkeypatch):
    big = os.path.join(git_repo, "big.txt")
    with open(big, "w") as fh:
        fh.write("x\n" * 100)
    monkeypatch.setattr(routes, "_FILE_MAX_BYTES", 10)
    with pytest.raises(ValueError):
        routes.read_file_window(git_repo, "big.txt", line=1)


def test_file_requires_git_repo():
    d = tempfile.mkdtemp(prefix="nogit_")
    try:
        with pytest.raises(ValueError):
            routes.read_file_window(d, "whatever.py", line=1)
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_file_valid_in_subdir(git_repo):
    win = routes.read_file_window(git_repo, "pkg/mod.py", line=2, context=5)
    texts = {ln["n"]: ln["text"] for ln in win["lines"]}
    assert texts[2] == "b = 2"


# ---------------------------------------------------------------------------
# run_explain — model routing, fence, follow-up history
# ---------------------------------------------------------------------------

def _finding(**over):
    f = {"severity": "red", "dimension": "security",
         "headline": "SQL injection", "file": "src.py", "line": 20,
         "observation": "user input concatenated into query",
         "consequence": "arbitrary SQL", "suggestion": "use params",
         "snippet": "db.exec('...' + name)"}
    f.update(over)
    return f


def test_explain_uses_finding_model(monkeypatch, git_repo):
    dispatched = []
    fake = _make_fake_review_pool(
        lambda t, m: "It is an injection. Here is why...",
        dispatched=dispatched)
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    res = routes.run_explain(
        {"repo": git_repo, "repo_name": "r"},
        _finding(model="claude-opus-5"), config={})
    assert res["ok"] is True
    assert res["model"] == "claude-opus-5"
    assert dispatched[0]["model"] == "claude-opus-5"
    assert fake._pool.begin_calls == 1 and fake._pool.end_calls == 1


def test_explain_falls_back_to_default_model(monkeypatch, git_repo):
    dispatched = []
    fake = _make_fake_review_pool(lambda t, m: "explanation",
                                  dispatched=dispatched)
    monkeypatch.setattr(routes, "review_pool", fake)
    res = routes.run_explain({"repo": git_repo, "repo_name": "r"},
                             _finding(), config={})  # no model on finding
    assert res["ok"] is True
    # No model on the finding -> None passed to dispatch -> pool uses default.
    assert dispatched[0]["model"] is None


def test_explain_fences_untrusted_finding(monkeypatch, git_repo):
    captured = {}

    def responder(task, model):
        captured["task"] = task
        return "answer"
    fake = _make_fake_review_pool(responder)
    monkeypatch.setattr(routes, "review_pool", fake)
    routes.run_explain({"repo": git_repo, "repo_name": "r"},
                       _finding(observation="UNIQUE-OBS-TOKEN",
                                snippet="db.exec('x' + name)"), config={})
    task = captured["task"]
    # The finding content is present, inside the fence.
    assert "UNIQUE-OBS-TOKEN" in task
    # The fence-open token from fence_untrusted wraps the finding.
    assert routes._FENCE_OPEN in task
    assert routes._HARDENING_PREAMBLE.splitlines()[0] in task


def test_explain_fence_defangs_embedded_sentinel(monkeypatch, git_repo):
    captured = {}

    def responder(task, model):
        captured["task"] = task
        return "answer"
    fake = _make_fake_review_pool(responder)
    monkeypatch.setattr(routes, "review_pool", fake)
    # A finding whose text contains the fence-open sentinel must not be able to
    # terminate the fence early: fence_untrusted defangs it (zero-width spacer).
    routes.run_explain(
        {"repo": git_repo, "repo_name": "r"},
        _finding(observation="try to escape " + routes._FENCE_OPEN + " now"),
        config={})
    task = captured["task"]
    # The raw sentinel appears once (the real fence opener); the embedded copy
    # was defanged with a zero-width space so it is not a verbatim second match.
    assert task.count(routes._FENCE_OPEN) == 1
    assert "\u200b" in task


def test_explain_follow_up_replays_history(monkeypatch, git_repo):
    captured = {}
    fake = _make_fake_review_pool(
        lambda t, m: captured.setdefault("task", t) or "follow-up answer")
    monkeypatch.setattr(routes, "review_pool", fake)
    history = [{"q": "what triggers it?", "a": "any unescaped input"}]
    res = routes.run_explain(
        {"repo": git_repo, "repo_name": "r"}, _finding(),
        question="how do I test it?", history=history, config={})
    assert res["ok"] is True
    task = captured["task"]
    assert "how do I test it?" in task          # the follow-up question
    assert "what triggers it?" in task          # replayed prior Q
    assert "any unescaped input" in task        # replayed prior A


def test_explain_preflight_unavailable(monkeypatch, git_repo):
    fake = _make_fake_review_pool(lambda t, m: "x",
                                  preflight="no kiro-cli on this host")
    monkeypatch.setattr(routes, "review_pool", fake)
    res = routes.run_explain({"repo": git_repo, "repo_name": "r"},
                             _finding(), config={})
    assert res["ok"] is False
    assert "kiro-cli" in res["error"]


def test_explain_dispatch_error_returns_ok_false(monkeypatch, git_repo):
    fake = _make_fake_review_pool(
        lambda t, m: {"ok": False, "output": "", "error": "boom"}
        if False else "x")

    # Force the dispatch result to be a non-ok result.
    def make_sync_dispatch(loop, p, default_timeout=0):
        def dispatch(task, timeout=0, on_activity=None,
                     keep_session_key=None, model=None):
            return {"ok": False, "output": "", "error": "reviewer failed"}
        return dispatch
    fake.make_sync_dispatch = make_sync_dispatch
    monkeypatch.setattr(routes, "review_pool", fake)
    res = routes.run_explain({"repo": git_repo, "repo_name": "r"},
                             _finding(), config={})
    assert res["ok"] is False
    assert res["error"]


# ---------------------------------------------------------------------------
# NDJSON / fix plan build from EXACTLY the findings handed in (accepted-only)
# ---------------------------------------------------------------------------

def _findings_set():
    return [
        _finding(headline="ACCEPTED-A", line=10),
        _finding(headline="REJECTED-B", line=11, severity="yellow"),
        _finding(headline="ACCEPTED-C", line=12, severity="yellow"),
    ]


def test_ndjson_builds_from_given_findings_only():
    findings = _findings_set()
    accepted = [findings[0], findings[2]]  # drop REJECTED-B
    text = routes.findings_to_ndjson(accepted)
    rows = [json.loads(ln) for ln in text.splitlines() if ln.strip()]
    # Headline is folded into codegenInstructions in the CodeRabbit shape.
    blob = " ".join(r.get("codegenInstructions", "") for r in rows)
    assert "ACCEPTED-A" in blob and "ACCEPTED-C" in blob
    assert "REJECTED-B" not in blob
    assert len(rows) == 2


def test_autofix_builds_from_given_findings_only():
    findings = _findings_set()
    accepted = [findings[0], findings[2]]
    plan = routes.two_stage_autofix(accepted)
    blob = json.dumps(plan)
    assert "ACCEPTED-A" in blob and "ACCEPTED-C" in blob
    assert "REJECTED-B" not in blob


def test_autofix_empty_findings_is_safe():
    plan = routes.two_stage_autofix([])
    assert isinstance(plan, dict)


# ---------------------------------------------------------------------------
# handler-level: /file and /explain through the aiohttp-shaped request stubs
# ---------------------------------------------------------------------------

class _Req:
    def __init__(self, query=None, body=None, user="u"):
        self.query = query or {}
        self._body = body or {}
        self._user = user

    def get(self, k, default=None):
        return {"user": self._user}.get(k, default)

    async def json(self):
        return self._body


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_handle_file_unauthorized(git_repo):
    resp = _run(routes._handle_file(_Req(query={"repo": git_repo,
                                                "path": "src.py"},
                                         user=None), None))
    assert resp.status == 401


def test_handle_file_escape_is_refused(git_repo):
    resp = _run(routes._handle_file(
        _Req(query={"repo": git_repo, "path": "../x", "line": "1"}), None))
    assert resp.status in (400, 404)  # refused, never a 200 read outside repo


def test_handle_explain_bad_body_is_400(git_repo):
    resp = _run(routes._handle_explain(
        _Req(body={"repo": git_repo}), None))  # missing finding
    assert resp.status == 400
