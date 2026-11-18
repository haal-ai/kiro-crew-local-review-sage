#!/usr/bin/env python3
"""Tests for the parallel per-aspect review fan-out in backend/routes.py.

Covers, without ever needing kiro-cli:
  * lane selection per scope (working=2, staged=4, branch=5; dimension coverage)
  * tolerant JSON extraction from chatty / fenced / empty lane output
  * merge + de-duplication across lanes (severity-wins, lane-tag union)
  * failed-lane handling (a failed lane is reported, never fatal)
  * the POST /run -> GET /run job lifecycle, driven by a FAKE review_pool whose
    dispatcher returns canned findings JSON (no ACP runtime, no subprocess)

The job-lifecycle test builds one REAL temporary git repo (git-init'd under the
source tree, NOT under the sandbox scratch dir) so build_scope produces a real
diff record; the reviewing itself is faked.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backend import routes  # noqa: E402
from backend import scope  # noqa: E402


# ---------------------------------------------------------------------------
# temp git repo — under the source tree (sandbox refuses git init in scratch)
# ---------------------------------------------------------------------------

def _run(repo: str, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True, env=env)


@pytest.fixture
def branch_repo():
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="prv_", dir=base)
    try:
        os.makedirs(d, exist_ok=True)
        _run(d, "init", "-q")
        _run(d, "config", "user.name", "Test Author")
        _run(d, "config", "user.email", "test@example.com")
        _run(d, "config", "commit.gpgsign", "false")
        with open(os.path.join(d, "README.md"), "w") as fh:
            fh.write("hello\n")
        _run(d, "add", "README.md")
        _run(d, "commit", "-q", "-m", "initial")
        _run(d, "branch", "-M", "main")
        _run(d, "checkout", "-q", "-b", "feature/x")
        with open(os.path.join(d, "new.py"), "w") as fh:
            fh.write("print('x')\n")
        _run(d, "add", "new.py")
        _run(d, "commit", "-q", "-m", "add new.py")
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# lane selection
# ---------------------------------------------------------------------------

def test_lanes_working_has_two_no_design():
    lanes = routes.lanes_for_scope("working")
    assert len(lanes) == 2
    assert not any(l["design"] for l in lanes)
    # Correctness/Errors/Concurrency + Security/Data integrity.
    dims = [d for l in lanes for d in l["dimensions"]]
    assert routes._CODE_DIMENSIONS[0] in dims  # correctness
    assert routes._CODE_DIMENSIONS[3] in dims  # security
    assert routes._CODE_DIMENSIONS[6] in dims  # data integrity


def test_lanes_staged_has_four_covering_all_nine():
    lanes = routes.lanes_for_scope("staged")
    assert len(lanes) == 4
    assert not any(l["design"] for l in lanes)
    covered = {d for l in lanes for d in l["dimensions"]}
    # Every one of the nine code dimensions is covered by exactly the 4 lanes.
    assert covered == set(routes._CODE_DIMENSIONS)


def test_lanes_branch_has_five_with_design():
    lanes = routes.lanes_for_scope("branch")
    assert len(lanes) == 5
    design_lanes = [l for l in lanes if l["design"]]
    assert len(design_lanes) == 1
    # The 4 code lanes still cover all nine code dimensions.
    covered = {d for l in lanes for d in l["dimensions"]}
    assert set(routes._CODE_DIMENSIONS).issubset(covered)


def test_lane_task_restricts_to_subset_and_fences():
    rec = {"scope_name": "staged", "repo_name": "r", "branch": "b",
           "description": "did a thing", "diff": "diff --git a/x b/x\n+y",
           "files": [{"path": "x", "diff": "+y"}],
           "depth": scope.depth_for("staged")}
    lane = routes.lanes_for_scope("staged")[1]  # security lane
    task = routes.build_lane_task(rec, lane)
    # The lane's own label appears; the untrusted-data fence is present.
    assert lane["label"] in task
    assert routes._FENCE_OPEN in task
    # Security dimension present, an unrelated dimension (Testing) absent.
    assert "Security" in task
    assert "Testing (coverage" not in task


def test_design_lane_task_carries_design_dimension():
    rec = {"scope_name": "branch", "repo_name": "r", "branch": "b",
           "description": "Branch: b", "diff": "diff --git a/x b/x\n+y",
           "files": [{"path": "x", "diff": "+y"}],
           "depth": scope.depth_for("branch")}
    design_lane = [l for l in routes.lanes_for_scope("branch") if l["design"]][0]
    task = routes.build_lane_task(rec, design_lane)
    assert "Design (the customer problem" in task


# ---------------------------------------------------------------------------
# tolerant JSON extraction
# ---------------------------------------------------------------------------

def test_extract_findings_plain_json():
    out = routes.extract_findings(
        '{"findings": [{"severity": "red", "file": "a.py", "line": 1, '
        '"headline": "bug"}], "counts": {"red": 1, "yellow": 0}}')
    assert len(out["findings"]) == 1
    assert out["findings"][0]["headline"] == "bug"


def test_extract_findings_from_fenced_block_with_prose():
    text = ("Here is my review.\n\n```json\n"
            '{"findings": [{"severity": "yellow", "file": "b.py", "headline": "nit"}]}'
            "\n```\nHope that helps!")
    out = routes.extract_findings(text)
    assert len(out["findings"]) == 1
    assert out["findings"][0]["severity"] == "yellow"
    # counts derived when absent.
    assert out["counts"]["yellow"] == 1


def test_extract_findings_empty_or_chatty_degrades():
    assert routes.extract_findings("no json here at all")["findings"] == []
    assert routes.extract_findings("")["findings"] == []
    # A JSON object with no findings key is not adopted.
    assert routes.extract_findings('{"note": "nothing"}')["findings"] == []


# ---------------------------------------------------------------------------
# merge + dedup
# ---------------------------------------------------------------------------

def test_merge_dedup_same_file_line_headline_keeps_highest_severity():
    lane_results = [
        {"lane": "security", "findings": [
            {"severity": "yellow", "file": "a.py", "line": 10, "headline": "SQL injection risk"}]},
        {"lane": "correctness", "findings": [
            {"severity": "red", "file": "a.py", "line": 10, "headline": "SQL Injection risk!"}]},
    ]
    merged = routes.merge_lane_findings(lane_results)
    assert len(merged) == 1
    # Higher severity (red) wins; both lane tags are unioned.
    assert merged[0]["severity"] == "red"
    assert set(merged[0]["lanes"]) == {"security", "correctness"}


def test_merge_distinct_findings_all_kept_and_ordered():
    lane_results = [
        {"lane": "quality", "findings": [
            {"severity": "yellow", "file": "z.py", "line": 5, "headline": "naming"}]},
        {"lane": "security", "findings": [
            {"severity": "red", "file": "a.py", "line": 1, "headline": "authz gap"}]},
    ]
    merged = routes.merge_lane_findings(lane_results)
    assert len(merged) == 2
    # red before yellow.
    assert merged[0]["severity"] == "red"
    assert merged[1]["severity"] == "yellow"
    # each carries its own lane tag.
    assert merged[0]["lanes"] == ["security"]


# ---------------------------------------------------------------------------
# fake review_pool — no kiro-cli, dispatcher returns canned findings
# ---------------------------------------------------------------------------

class _FakePool:
    def __init__(self):
        self.begin_calls = 0
        self.end_calls = 0
        self.concurrent = 0
        self.max_concurrent = 0

    async def begin_batch(self):
        self.begin_calls += 1

    async def end_batch(self):
        self.end_calls += 1


def _make_fake_review_pool(responses, *, preflight="", track=None):
    """Build a fake ``review_pool`` module.

    ``responses`` maps a substring found in a lane task -> the raw output string
    that lane's dispatch returns (or an Exception instance to raise). Unmatched
    tasks return an empty-findings JSON. ``preflight`` is the runtime_preflight
    return (``""`` = available). ``track`` optionally records concurrency.
    """
    mod = types.SimpleNamespace()
    pool = _FakePool()

    def runtime_preflight():
        return preflight

    def get_pool():
        return pool

    def make_sync_dispatch(loop, p, default_timeout=0):
        def dispatch(task, timeout=0, on_activity=None, keep_session_key=None):
            if track is not None:
                track["in_flight"] = track.get("in_flight", 0) + 1
                track["max"] = max(track.get("max", 0), track["in_flight"])
            try:
                for needle, resp in responses.items():
                    if needle in task:
                        if isinstance(resp, Exception):
                            raise resp
                        return {"ok": True, "output": resp, "error": ""}
                return {"ok": True, "output": '{"findings": []}', "error": ""}
            finally:
                if track is not None:
                    track["in_flight"] -= 1
        return dispatch

    class ReviewRuntimeUnavailable(RuntimeError):
        pass

    mod.runtime_preflight = runtime_preflight
    mod.get_pool = get_pool
    mod.make_sync_dispatch = make_sync_dispatch
    mod.ReviewRuntimeUnavailable = ReviewRuntimeUnavailable
    mod._pool = pool
    return mod


def _drain_jobs():
    routes._JOBS.clear()
    routes._JOBS_ORDER.clear()


def test_run_job_lifecycle_merges(monkeypatch, branch_repo):
    """POST /run builds lanes + a real diff record, the fake dispatcher returns
    findings per lane, and once terminal the merged findings + report are ready."""
    _drain_jobs()
    responses = {
        "Security · Data integrity":
            '{"findings": [{"severity": "red", "file": "new.py", "line": 1, '
            '"headline": "hardcoded secret", "dimension": "Security"}]}',
        "Correctness":
            '{"findings": [{"severity": "yellow", "file": "new.py", "line": 1, '
            '"headline": "print left in", "dimension": "Correctness"}]}',
    }
    fake = _make_fake_review_pool(responses)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    lanes = routes.lanes_for_scope("branch")
    job = {"job_id": "testjob01", "status": "queued", "scope": "branch",
           "repo": "r", "lanes": {}}
    for lane in lanes:
        job["lanes"][lane["id"]] = routes._lane_state(lane, "queued")

    asyncio.run(routes._run_job(job, record, lanes, cfg))

    assert job["status"] == "done"
    # Both non-empty lanes contributed; distinct file/headline -> 2 findings.
    heads = {f["headline"] for f in job["findings"]}
    assert "hardcoded secret" in heads
    assert "print left in" in heads
    # A Focus Report was built.
    assert job.get("report") is not None
    # Batch was opened and closed exactly once.
    assert fake._pool.begin_calls == 1
    assert fake._pool.end_calls == 1


def test_run_job_failed_lane_is_reported_not_fatal(monkeypatch, branch_repo):
    _drain_jobs()
    responses = {
        "Security · Data integrity": RuntimeError("lane blew up"),
        "Correctness":
            '{"findings": [{"severity": "red", "file": "new.py", "line": 2, '
            '"headline": "off by one"}]}',
    }
    fake = _make_fake_review_pool(responses)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    lanes = routes.lanes_for_scope("branch")
    job = {"job_id": "testjob02", "status": "queued", "scope": "branch",
           "repo": "r", "lanes": {}}
    for lane in lanes:
        job["lanes"][lane["id"]] = routes._lane_state(lane, "queued")

    asyncio.run(routes._run_job(job, record, lanes, cfg))

    # The job still completes and reports the failed lane.
    assert job["status"] == "done"
    assert job["partial"] is True
    assert "security" in job["failed_lanes"]
    # The surviving lane's finding still made it into the merge.
    assert any(f["headline"] == "off by one" for f in job["findings"])
    # Batch always closed even with a failing lane.
    assert fake._pool.end_calls == 1


def test_run_job_preflight_unavailable_fails_fast(monkeypatch, branch_repo):
    _drain_jobs()
    fake = _make_fake_review_pool({}, preflight="no kiro-cli on this host")
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    lanes = routes.lanes_for_scope("branch")
    job = {"job_id": "testjob03", "status": "queued", "scope": "branch",
           "repo": "r", "lanes": {}}
    for lane in lanes:
        job["lanes"][lane["id"]] = routes._lane_state(lane, "queued")

    asyncio.run(routes._run_job(job, record, lanes, cfg))

    assert job["status"] == "failed"
    assert "no kiro-cli" in job["error"]
    # No batch opened when preflight fails.
    assert fake._pool.begin_calls == 0
    # Every lane marked failed with the reason.
    assert all(st["status"] == "failed" for st in job["lanes"].values())


def test_run_job_dispatches_lanes_concurrently(monkeypatch, branch_repo):
    """The lanes fan out concurrently: max simultaneous in-flight dispatches > 1."""
    _drain_jobs()
    track = {"in_flight": 0, "max": 0}

    # Every lane blocks briefly so overlap is observable. The fake dispatch runs
    # in a worker thread (asyncio.to_thread), so a short sleep lets siblings enter.
    class _SlowResp(str):
        pass

    responses = {}
    fake = _make_fake_review_pool(responses, track=track)

    # Wrap the dispatcher to sleep, exposing concurrency.
    orig_make = fake.make_sync_dispatch

    def make_sync_dispatch(loop, p, default_timeout=0):
        inner = orig_make(loop, p, default_timeout)
        import time

        def dispatch(task, timeout=0, on_activity=None, keep_session_key=None):
            track["in_flight"] = track.get("in_flight", 0) + 1
            track["max"] = max(track.get("max", 0), track["in_flight"])
            try:
                time.sleep(0.15)
                return {"ok": True, "output": '{"findings": []}', "error": ""}
            finally:
                track["in_flight"] -= 1
        return dispatch

    fake.make_sync_dispatch = make_sync_dispatch
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    lanes = routes.lanes_for_scope("branch")  # 5 lanes
    job = {"job_id": "testjob04", "status": "queued", "scope": "branch",
           "repo": "r", "lanes": {}}
    for lane in lanes:
        job["lanes"][lane["id"]] = routes._lane_state(lane, "queued")

    asyncio.run(routes._run_job(job, record, lanes, cfg))

    assert job["status"] == "done"
    # More than one lane was dispatched at the same time.
    assert track["max"] > 1


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
