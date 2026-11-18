#!/usr/bin/env python3
"""Tests for the UX-state backend in backend/routes.py (this task).

Covers, without ever needing kiro-cli:
  * job PERSISTENCE round-trip: _persist_job writes an atomic 0600 file that
    _job_from_disk rebuilds losslessly (meta, lanes, findings, triage), and the
    write goes through a temp file + os.replace (no partial file, no .tmp leak).
  * GET /jobs LISTING: a compact recent-reviews row per registered job, newest
    first, with the summary fields the UI needs.
  * GET /jobs?id= returns ONE full job with results, and POST /jobs saves the
    per-finding triage map back onto the job (and re-persists it).
  * INTERRUPTED-ON-LOAD: a persisted job whose status was still running when the
    gateway died is hydrated as "interrupted" (a terminal state), never left as a
    phantom "running" job with no task behind it.
  * LANE VISIBILITY: after a real _run_job (fake dispatcher), the job status view
    exposes each lane's session_id, model, elapsed and activity fields, and the
    on_session / on_activity hooks the dispatcher fires land on the lane state.

Temp git repos are git-init'd under the source tree (.pytest_tmp, gitignored),
never the sandbox scratch dir, with user.name/email set. The data dir is
redirected to a per-test temp dir so no real app data is touched.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backend import routes  # noqa: E402
from backend import scope  # noqa: E402


# ---------------------------------------------------------------------------
# redirect the app data dir to a temp dir per test (so nothing real is touched)
# ---------------------------------------------------------------------------

@pytest.fixture
def data_dir(monkeypatch, tmp_path):
    d = tmp_path / "data"
    d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(routes, "_data_dir", lambda: d)
    # Start every test from a clean in-memory registry.
    routes._JOBS.clear()
    routes._JOBS_ORDER.clear()
    yield d
    routes._JOBS.clear()
    routes._JOBS_ORDER.clear()


# ---------------------------------------------------------------------------
# temp git repo (branch scope) — under the source tree, gitignored
# ---------------------------------------------------------------------------

def _git(repo: str, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True, env=env)


@pytest.fixture
def branch_repo():
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="ux_", dir=base)
    try:
        _git(d, "init", "-q")
        _git(d, "config", "user.name", "Test Author")
        _git(d, "config", "user.email", "test@example.com")
        _git(d, "config", "commit.gpgsign", "false")
        with open(os.path.join(d, "README.md"), "w") as fh:
            fh.write("hello\n")
        _git(d, "add", "README.md")
        _git(d, "commit", "-q", "-m", "initial")
        _git(d, "branch", "-M", "main")
        _git(d, "checkout", "-q", "-b", "feature/x")
        with open(os.path.join(d, "new.py"), "w") as fh:
            fh.write("import os\nAPI_KEY = 'sk-hardcoded'\nprint(API_KEY)\n")
        _git(d, "add", "new.py")
        _git(d, "commit", "-q", "-m", "add new.py with a secret")
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# fake review_pool whose dispatch fires on_session + on_activity
# ---------------------------------------------------------------------------

class _FakePool:
    def __init__(self):
        self.begin_calls = 0
        self.end_calls = 0

    async def begin_batch(self):
        self.begin_calls += 1

    async def end_batch(self):
        self.end_calls += 1


def _make_fake_review_pool(responses, *, preflight=""):
    """A fake review_pool whose dispatch FIRES on_session + on_activity, so the
    lane-visibility wiring is exercised end to end (no ACP runtime)."""
    mod = types.SimpleNamespace()
    pool = _FakePool()

    def runtime_preflight():
        return preflight

    def get_pool():
        return pool

    def make_sync_dispatch(loop, p, default_timeout=0):
        # Full real signature incl. on_session (position 6) so _call_dispatch
        # passes every hook.
        def dispatch(task, timeout=0, on_activity=None, keep_session_key=None,
                     model=None, on_session=None):
            if on_session is not None:
                on_session("sid-" + str(abs(hash(task)) % 100000), model or "test-model")
            if on_activity is not None:
                on_activity("reading files", 1)
            for needle, resp in responses.items():
                if needle in task:
                    if isinstance(resp, Exception):
                        raise resp
                    return {"ok": True, "output": resp, "error": ""}
            return {"ok": True, "output": '{"findings": []}', "error": ""}
        return dispatch

    class ReviewRuntimeUnavailable(RuntimeError):
        pass

    mod.runtime_preflight = runtime_preflight
    mod.get_pool = get_pool
    mod.make_sync_dispatch = make_sync_dispatch
    mod.ReviewRuntimeUnavailable = ReviewRuntimeUnavailable
    mod._pool = pool
    return mod


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _Req:
    def __init__(self, query=None, body=None, user="u"):
        self.query = query or {}
        self._body = body or {}
        self._user = user

    def get(self, k, default=None):
        return {"user": self._user}.get(k, default)

    async def json(self):
        return self._body


# ---------------------------------------------------------------------------
# 1) job persistence round-trip + atomic write
# ---------------------------------------------------------------------------

def _sample_job(job_id="jobpersist1"):
    return {
        "job_id": job_id, "status": "done", "mode": "aspect", "scope": "branch",
        "repo": "myrepo", "repo_path": "/tmp/myrepo", "base": "main",
        "diff_bytes": 123, "file_count": 2, "started": 1000.0, "finished": 1002.5,
        "error": "", "partial": False, "failed_lanes": [],
        "lanes": {
            "code": {"id": "code", "label": "Correctness", "status": "done",
                     "error": "", "findings": [{"severity": "red", "headline": "x"}],
                     "raw": "raw-output", "session_id": "sid-1",
                     "model": "claude-opus-5", "elapsed": 4.2,
                     "activity": "reading files"},
        },
        "findings": [{"severity": "red", "headline": "x", "file": "a.py", "line": 1}],
        "counts": {"red": 1, "yellow": 0},
        "report": {"ok": True}, "html": "<b>report</b>",
        "triage": {"a.py:1:x#0": True},
    }


def test_persist_job_roundtrip(data_dir):
    job = _sample_job()
    routes._persist_job(job)
    path = routes._job_persist_path(job["job_id"])
    assert path.is_file()
    # 0600 permissions on the persisted file.
    assert (os.stat(path).st_mode & 0o777) == 0o600
    # No temp file left behind.
    assert not path.with_suffix(".json.tmp").exists()
    # Round-trips losslessly through _job_from_disk.
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["schema"] == routes._JOB_SCHEMA
    rebuilt = routes._job_from_disk(doc)
    assert rebuilt["job_id"] == job["job_id"]
    assert rebuilt["repo"] == "myrepo"
    assert rebuilt["findings"] == job["findings"]
    assert rebuilt["triage"] == {"a.py:1:x#0": True}
    assert rebuilt["lanes"]["code"]["session_id"] == "sid-1"
    assert rebuilt["lanes"]["code"]["model"] == "claude-opus-5"
    assert rebuilt["lanes"]["code"]["elapsed"] == 4.2


def test_persist_job_caps_raw_output(data_dir):
    job = _sample_job("jobcap1")
    job["lanes"]["code"]["raw"] = "x" * (routes._RAW_OUTPUT_CAP + 5000)
    routes._persist_job(job)
    doc = json.loads(routes._job_persist_path("jobcap1").read_text(encoding="utf-8"))
    assert len(doc["lanes"]["code"]["raw"]) == routes._RAW_OUTPUT_CAP


# ---------------------------------------------------------------------------
# 2) GET /jobs listing + GET /jobs?id= + POST /jobs triage
# ---------------------------------------------------------------------------

def test_jobs_listing(data_dir):
    routes._register_job(_sample_job("j1"))
    routes._register_job(_sample_job("j2"))
    resp = _run(routes._handle_jobs(_Req(), None))
    assert resp.status == 200
    body = json.loads(resp.text)
    ids = [r["job_id"] for r in body["jobs"]]
    # Newest first (register inserts at head).
    assert ids[:2] == ["j2", "j1"]
    row = body["jobs"][0]
    for k in ("job_id", "repo", "scope", "mode", "status", "finding_count",
              "started"):
        assert k in row
    assert row["finding_count"] == 1


def test_jobs_listing_unauthorized(data_dir):
    resp = _run(routes._handle_jobs(_Req(user=None), None))
    assert resp.status == 401


def test_jobs_single_with_results(data_dir):
    routes._register_job(_sample_job("jsingle"))
    resp = _run(routes._handle_jobs(_Req(query={"id": "jsingle"}), None))
    assert resp.status == 200
    body = json.loads(resp.text)
    assert body["job_id"] == "jsingle"
    # include_results=True path: merged findings present.
    assert body["findings"] and body["findings"][0]["headline"] == "x"
    assert body["html"] == "<b>report</b>"


def test_jobs_single_unknown_is_404(data_dir):
    resp = _run(routes._handle_jobs(_Req(query={"id": "nope"}), None))
    assert resp.status == 404


def test_post_jobs_saves_triage(data_dir):
    routes._register_job(_sample_job("jt"))
    resp = _run(routes._handle_jobs_post(
        _Req(body={"id": "jt", "triage": {"a.py:1:x#0": False, "b:2:y#1": True}}), None))
    assert resp.status == 200
    body = json.loads(resp.text)
    assert body["ok"] is True
    assert body["triage"] == {"a.py:1:x#0": False, "b:2:y#1": True}
    # It landed on the in-memory job AND was re-persisted to disk.
    assert routes._JOBS["jt"]["triage"]["a.py:1:x#0"] is False
    doc = json.loads(routes._job_persist_path("jt").read_text(encoding="utf-8"))
    assert doc["triage"]["b:2:y#1"] is True


def test_post_jobs_bad_body_is_400(data_dir):
    routes._register_job(_sample_job("jb"))
    resp = _run(routes._handle_jobs_post(_Req(body={"id": "jb"}), None))  # no triage
    assert resp.status == 400


# ---------------------------------------------------------------------------
# 3) interrupted-on-load marking
# ---------------------------------------------------------------------------

def test_running_job_hydrates_as_interrupted(data_dir):
    # A job persisted while still "running" (as if the gateway died mid-review).
    running = _sample_job("jrun")
    running["status"] = "running"
    running["finished"] = None
    running["lanes"]["code"]["status"] = "running"
    routes._persist_job(running)
    # Fresh registry, then hydrate from disk.
    routes._JOBS.clear()
    routes._JOBS_ORDER.clear()
    routes._load_persisted_jobs()
    assert "jrun" in routes._JOBS
    job = routes._JOBS["jrun"]
    assert job["status"] == "interrupted"
    assert job["lanes"]["code"]["status"] == "interrupted"
    assert "restart" in (job.get("error") or "").lower()
    # The interrupted state was re-persisted (not just in memory).
    doc = json.loads(routes._job_persist_path("jrun").read_text(encoding="utf-8"))
    assert doc["status"] == "interrupted"


def test_done_job_hydrates_unchanged(data_dir):
    routes._persist_job(_sample_job("jdone"))
    routes._JOBS.clear()
    routes._JOBS_ORDER.clear()
    routes._load_persisted_jobs()
    assert routes._JOBS["jdone"]["status"] == "done"


# ---------------------------------------------------------------------------
# 4) lane visibility — session_id / model / elapsed / activity after a real run
# ---------------------------------------------------------------------------

def test_run_job_exposes_lane_session_model_activity(data_dir, branch_repo, monkeypatch):
    responses = {
        "Security · Data integrity":
            '{"findings": [{"severity": "red", "file": "new.py", "line": 1, '
            '"headline": "hardcoded secret"}]}',
    }
    fake = _make_fake_review_pool(responses)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    lanes = routes.lanes_for_scope("branch")
    job = {"job_id": "jvis", "status": "queued", "scope": "branch",
           "repo": "r", "started": time.time(), "lanes": {}}
    for lane in lanes:
        job["lanes"][lane["id"]] = routes._lane_state(lane, "queued")

    _run(routes._run_job(job, record, lanes, cfg))
    assert job["status"] == "done"

    # Every lane carries the visibility fields.
    for st in job["lanes"].values():
        assert "session_id" in st
        assert "model" in st
        assert "elapsed" in st
        assert "activity" in st
        if st["status"] == "done":
            # The on_session hook fired -> a session id landed.
            assert st["session_id"].startswith("sid-")
            assert st["model"] == "test-model"
            assert st["elapsed"] is not None

    # The client view (_job_view) exposes them too.
    view = routes._job_view(job)
    lane0 = view["lanes"][0]
    for k in ("session_id", "model", "elapsed", "activity"):
        assert k in lane0

    # And the finished job persisted itself with those fields.
    doc = json.loads(routes._job_persist_path("jvis").read_text(encoding="utf-8"))
    assert any(l.get("session_id", "").startswith("sid-")
               for l in doc["lanes"].values())


def test_on_session_hook_reaches_lane_state(data_dir, branch_repo, monkeypatch):
    # A lane's session id is captured even when it returns zero findings.
    fake = _make_fake_review_pool({})  # every lane -> empty findings
    monkeypatch.setattr(routes, "review_pool", fake)
    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    lanes = routes.lanes_for_scope("branch")
    job = {"job_id": "jsess", "status": "queued", "scope": "branch",
           "repo": "r", "started": time.time(), "lanes": {}}
    for lane in lanes:
        job["lanes"][lane["id"]] = routes._lane_state(lane, "queued")
    _run(routes._run_job(job, record, lanes, cfg))
    done = [st for st in job["lanes"].values() if st["status"] == "done"]
    assert done and all(st["session_id"].startswith("sid-") for st in done)
