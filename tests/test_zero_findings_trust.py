#!/usr/bin/env python3
"""Tests that a zero-findings "Run review" is TRUSTWORTHY.

Covers the four fixes that make a zero result mean "clean" rather than "the
reviewer silently produced nothing usable":

  1. Silent parse failure -> a lane whose output is prose / narrated tool calls /
     empty is marked ``unparsed`` (terminal, treated like failed), with the raw
     output retained; valid JSON with ``findings: []`` stays ``done``.
  2. Empty diff -> build_scope raises ScopeError for the working AND staged
     scopes (not just branch), with a plain message.
  3. Repo context -> build_review_task embeds the absolute repo path, a read-only
     context permission, and the firm final-output rule.
  4. The GET /prompt handler returns the exact lane prompt text.

Temp git repos are created with tempfile.mkdtemp(dir=<repo root>) — NOT tmp_path
— because the KiroCrew sandbox refuses ``git init`` under the scratch dir.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backend import routes  # noqa: E402
from backend import scope  # noqa: E402


# ---------------------------------------------------------------------------
# temp git repo helpers — under the source tree, sandbox refuses scratch
# ---------------------------------------------------------------------------

def _run(repo: str, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True, env=env)


def _init_repo(d: str) -> None:
    _run(d, "init", "-q")
    _run(d, "config", "user.name", "Test Author")
    _run(d, "config", "user.email", "test@example.com")
    _run(d, "config", "commit.gpgsign", "false")
    with open(os.path.join(d, "README.md"), "w") as fh:
        fh.write("hello\n")
    _run(d, "add", "README.md")
    _run(d, "commit", "-q", "-m", "initial")
    _run(d, "branch", "-M", "main")


@pytest.fixture
def clean_repo():
    """A repo with a single committed file and a clean working tree."""
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="zft_", dir=base)
    try:
        _init_repo(d)
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def dirty_repo():
    """A repo with a tracked-but-uncommitted change (working scope has a diff)."""
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="zft_", dir=base)
    try:
        _init_repo(d)
        with open(os.path.join(d, "README.md"), "a") as fh:
            fh.write("a change\n")
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# 1) parse-signalling: unparsed vs done
# ---------------------------------------------------------------------------

def test_parse_lane_output_prose_is_unparsed():
    out = routes.parse_lane_output("Here is my review. I read the files and found no issues.")
    assert out["parsed"] is False
    assert out["obj"]["findings"] == []
    assert "Here is my review" in out["raw"]


def test_parse_lane_output_empty_string_is_unparsed():
    out = routes.parse_lane_output("")
    assert out["parsed"] is False
    assert out["raw"] == ""
    out2 = routes.parse_lane_output("   \n  \t ")
    assert out2["parsed"] is False


def test_parse_lane_output_findings_empty_is_parsed_done():
    # A genuine clean review: valid JSON object, findings: [] -> parsed True.
    out = routes.parse_lane_output('{"findings": [], "counts": {"red": 0, "yellow": 0}}')
    assert out["parsed"] is True
    assert out["obj"]["findings"] == []


def test_parse_lane_output_fenced_with_findings_is_parsed():
    text = ("I reviewed it.\n```json\n"
            '{"findings": [{"severity": "red", "file": "a.py", "headline": "bug"}]}'
            "\n```\n")
    out = routes.parse_lane_output(text)
    assert out["parsed"] is True
    assert len(out["obj"]["findings"]) == 1


def test_parse_lane_output_object_without_findings_key_is_unparsed():
    # A JSON object that is not a review result must not be trusted as clean.
    out = routes.parse_lane_output('{"note": "I am thinking about it"}')
    assert out["parsed"] is False


def test_run_lane_prose_marks_unparsed_and_keeps_raw():
    """A lane whose reviewer returns prose is marked unparsed (not done),
    retains the raw output, and its 0 findings are never presented as clean."""
    job = {"lanes": {}}
    lane = {"id": "security", "label": "Security · Data integrity"}

    prose = "I looked at the diff and everything seems fine, no problems found."

    def dispatch(task, timeout):
        return {"ok": True, "output": prose, "error": ""}

    asyncio.run(routes._run_lane(job, lane, "task text", dispatch))
    st = job["lanes"]["security"]
    assert st["status"] == "unparsed"
    assert st["findings"] == []
    assert prose in st["raw"]
    assert "no parseable JSON" in st["error"]


def test_run_lane_findings_empty_json_is_done():
    job = {"lanes": {}}
    lane = {"id": "correctness", "label": "Correctness"}

    def dispatch(task, timeout):
        return {"ok": True, "output": '{"findings": [], "counts": {"red": 0, "yellow": 0}}',
                "error": ""}

    asyncio.run(routes._run_lane(job, lane, "task text", dispatch))
    st = job["lanes"]["correctness"]
    assert st["status"] == "done"
    assert st["findings"] == []


def test_run_lane_empty_output_is_unparsed():
    job = {"lanes": {}}
    lane = {"id": "quality", "label": "Readability · Testing"}

    def dispatch(task, timeout):
        return {"ok": True, "output": "", "error": ""}

    asyncio.run(routes._run_lane(job, lane, "task text", dispatch))
    assert job["lanes"]["quality"]["status"] == "unparsed"


# ---------------------------------------------------------------------------
# 1b) unparsed lane is treated like failed in the job accounting
# ---------------------------------------------------------------------------

def test_run_job_unparsed_lane_marked_partial(monkeypatch, dirty_repo):
    from tests.test_parallel_review import _make_fake_review_pool  # reuse fake pool
    routes._JOBS.clear(); routes._JOBS_ORDER.clear()
    responses = {
        "Security · Data integrity": "just some prose, no json here",
        "Correctness":
            '{"findings": [{"severity": "red", "file": "README.md", "line": 1, '
            '"headline": "x"}]}',
    }
    fake = _make_fake_review_pool(responses)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(dirty_repo, "working")
    lanes = routes.lanes_for_scope("working")
    job = {"job_id": "zftjob", "status": "queued", "scope": "working",
           "repo": "r", "base": "", "diff_bytes": 0, "file_count": 0, "lanes": {}}
    for lane in lanes:
        job["lanes"][lane["id"]] = routes._lane_state(lane, "queued")

    asyncio.run(routes._run_job(job, record, lanes, cfg))

    assert job["status"] == "done"
    assert job["partial"] is True
    assert "security" in job["failed_lanes"]
    # The parseable lane still contributed a finding.
    assert any(f["headline"] == "x" for f in job["findings"])
    # The unparsed lane is terminal in the job view.
    view = routes._job_view(job)
    assert view["all_terminal"] is True
    sec = next(l for l in view["lanes"] if l["id"] == "security")
    assert sec["status"] == "unparsed"
    assert sec["raw"]  # raw output exposed for the toggle


# ---------------------------------------------------------------------------
# 2) empty diff -> ScopeError for working AND staged
# ---------------------------------------------------------------------------

def test_working_scope_empty_diff_raises(clean_repo):
    with pytest.raises(scope.ScopeError) as ei:
        scope.build_scope(clean_repo, "working")
    assert "No uncommitted changes" in str(ei.value)


def test_staged_scope_empty_diff_raises(clean_repo):
    # No unpushed commits vs the (self-)base -> empty staged diff -> ScopeError.
    # There is no upstream and only one branch; detect_base raises ScopeError for
    # the single-branch case, which is also acceptable (still a 400, still refuses
    # an empty review). Either way build_scope must NOT return an empty diff.
    with pytest.raises(scope.ScopeError):
        scope.build_scope(clean_repo, "staged")


def test_staged_scope_empty_diff_with_base_raises(clean_repo):
    # Give a real base ref that equals HEAD so the range is empty but detection
    # succeeds — this exercises the empty-diff guard specifically.
    _run(clean_repo, "branch", "otherbase")  # points at same commit as HEAD
    with pytest.raises(scope.ScopeError) as ei:
        scope.build_scope(clean_repo, "staged", base="otherbase")
    assert "No unpushed commits" in str(ei.value)


# ---------------------------------------------------------------------------
# 3) build_review_task includes the absolute repo path + the output rule
# ---------------------------------------------------------------------------

def test_review_task_includes_repo_path_and_output_rule():
    rec = {
        "scope_name": "working", "repo": "/abs/path/to/myrepo", "repo_name": "myrepo",
        "branch": "main", "base": "", "head": "HEAD",
        "description": "", "diff": "diff --git a/x b/x\n+y",
        "files": [{"path": "x", "diff": "+y"}],
        "depth": scope.depth_for("working"),
    }
    task = routes.build_review_task(rec)
    assert "/abs/path/to/myrepo" in task
    assert "You may READ files under /abs/path/to/myrepo" in task
    assert "read-only" in task
    assert "OUTPUT RULE" in task
    assert "single JSON object" in task
    # Fencing preserved.
    assert routes._FENCE_OPEN in task


def test_lane_task_also_carries_repo_path():
    rec = {
        "scope_name": "branch", "repo": "/abs/repo2", "repo_name": "repo2",
        "branch": "feat", "base": "origin/main", "head": "HEAD",
        "description": "Branch: feat", "diff": "diff --git a/x b/x\n+y",
        "files": [{"path": "x", "diff": "+y"}],
        "depth": scope.depth_for("branch"),
    }
    lane = routes.lanes_for_scope("branch")[0]
    task = routes.build_lane_task(rec, lane)
    assert "/abs/repo2" in task
    assert "OUTPUT RULE" in task


# ---------------------------------------------------------------------------
# 4) GET /prompt handler returns the exact lane prompt text
# ---------------------------------------------------------------------------

class _FakeRequest:
    def __init__(self, query, user="dashboard"):
        self.query = query
        self._user = user

    def get(self, key, default=None):
        if key == "user":
            return self._user
        return default


def test_prompt_handler_returns_prompt_text(dirty_repo):
    req = _FakeRequest({"repo": dirty_repo, "scope": "working", "lane": "security"})
    resp = asyncio.run(routes._handle_prompt(req, None))
    body = resp.text
    assert "Local Review Sage" in body
    assert "OUTPUT RULE" in body
    assert dirty_repo in body
    # It is the security lane's prompt.
    assert "Security" in body


def test_prompt_handler_unauthorized_without_user(dirty_repo):
    req = _FakeRequest({"repo": dirty_repo, "scope": "working"}, user=None)
    resp = asyncio.run(routes._handle_prompt(req, None))
    assert resp.status == 401


def test_prompt_handler_bad_scope_400(dirty_repo):
    req = _FakeRequest({"repo": dirty_repo, "scope": "nonsense"})
    resp = asyncio.run(routes._handle_prompt(req, None))
    assert resp.status == 400


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
