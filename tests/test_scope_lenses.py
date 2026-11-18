"""Scope-specific lenses: each review scope runs its own lane set, and the user
can change the set per run.

  * working  -> + wip-hygiene (leaks, debug leftovers, unfinished work, untracked)
  * staged   -> + commit-hygiene (message vs patch, structure, secrets in history)
  * branch   -> + compat (compatibility & migration vs base; panel default)

The reviewing is FAKED (canned dispatcher, no ACP runtime). Temp git repos live
under the source tree (.pytest_tmp, gitignored), like the other test modules.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backend import routes, scope  # noqa: E402
from tests.test_explain_mode_commitmsg import (  # noqa: E402,F401
    _Req, _fake_pool_new_signature, _git, _make_dirty, _run, git_repo)

CFG = routes.DEFAULT_CONFIG
_CLEAN = json.dumps({"verdict": "PASS", "findings": [], "counts": {"red": 0, "yellow": 0}})


def _ids(lanes):
    return [l["id"] for l in lanes]


# ---------------------------------------------------------------------------
# default lane set per scope and mode
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["aspect", "panel"])
def test_each_scope_runs_its_own_lens_by_default(mode):
    _, working = routes.lanes_for_mode("working", mode, CFG)
    _, staged = routes.lanes_for_mode("staged", mode, CFG)
    _, branch = routes.lanes_for_mode("branch", mode, CFG)
    assert "wip-hygiene" in _ids(working)
    assert "commit-hygiene" in _ids(staged)
    # The scope lenses do not leak into the other scopes' defaults.
    assert "commit-hygiene" not in _ids(working)
    assert "wip-hygiene" not in _ids(staged) and "wip-hygiene" not in _ids(branch)
    # The three scopes differ from each other.
    assert len({tuple(_ids(working)), tuple(_ids(staged)), tuple(_ids(branch))}) == 3


def test_branch_panel_adds_compat_and_aspect_keeps_design():
    _, panel = routes.lanes_for_mode("branch", "panel", CFG)
    assert "compat" in _ids(panel) and "design" in _ids(panel)
    _, aspect = routes.lanes_for_mode("branch", "aspect", CFG)
    assert _ids(aspect) == ["correctness", "security", "resource", "quality", "design"]


def test_config_override_and_broken_config_fallback():
    cfg = json.loads(json.dumps(CFG))
    cfg["lanes_by_scope"]["aspect"]["working"] = ["security"]
    assert _ids(routes.lanes_for_mode("working", "aspect", cfg)[1]) == ["security"]
    # A broken entry falls back to the built-in default, never to an empty run.
    cfg["lanes_by_scope"] = {"aspect": "nonsense"}
    assert _ids(routes.lanes_for_mode("working", "aspect", cfg)[1]) == \
        ["correctness", "security", "wip-hygiene"]


# ---------------------------------------------------------------------------
# user selection
# ---------------------------------------------------------------------------

def test_selection_runs_exactly_the_picked_lanes_in_catalog_order():
    mode, lanes = routes.lanes_for_mode(
        "working", "aspect", CFG, selected=["compat", "correctness", "nope"])
    assert mode == "aspect"
    assert _ids(lanes) == ["correctness", "compat"]  # unknown id ignored


def test_selection_with_no_known_lane_is_refused():
    with pytest.raises(ValueError):
        routes.lanes_for_mode("working", "panel", CFG, selected=["nope"])
    with pytest.raises(ValueError):
        routes.lanes_for_mode("working", "panel", CFG, selected=[])


def test_lens_lane_in_aspect_mode_uses_default_model():
    _, lanes = routes.lanes_for_mode("working", "aspect", CFG)
    wip = next(l for l in lanes if l["id"] == "wip-hygiene")
    assert wip["lens"] == "wip-hygiene" and wip["model"] == ""
    _, plan = routes.lanes_for_mode("working", "panel", CFG)
    wip_p = next(l for l in plan if l["id"] == "wip-hygiene")
    assert wip_p["model"] == routes.panel_model_map(CFG)["claude"]


# ---------------------------------------------------------------------------
# scope context the scope lenses read
# ---------------------------------------------------------------------------

def test_working_record_lists_untracked_files(git_repo):
    _make_dirty(git_repo)
    with open(os.path.join(git_repo, ".env"), "w") as fh:
        fh.write("X=1\n")
    rec = scope.build_scope(git_repo, "working")
    assert ".env" in rec["untracked"]
    task = routes.build_lens_task(
        rec, next(l for l in routes.lane_catalog("aspect", CFG) if l["id"] == "wip-hygiene"),
        CFG)
    assert "UNTRACKED FILES" in task and ".env" in task
    assert routes._FENCE_OPEN in task


def test_staged_record_carries_per_commit_log_with_history_only_content(git_repo):
    _git(git_repo, "branch", "base-point")
    _git(git_repo, "branch", "--set-upstream-to=base-point")
    with open(os.path.join(git_repo, "cfg.py"), "w") as fh:
        fh.write("TOKEN = 'history-only-marker'\n")
    _git(git_repo, "add", "-A")
    _git(git_repo, "commit", "-q", "-m", "feat: add config")
    with open(os.path.join(git_repo, "cfg.py"), "w") as fh:
        fh.write("TOKEN = None\n")
    _git(git_repo, "commit", "-q", "-am", "fix: drop token")
    rec = scope.build_scope(git_repo, "staged")
    # Invisible in the net diff, present in the per-commit log.
    assert "history-only-marker" not in rec["diff"]
    assert "history-only-marker" in rec["commit_log"]
    # Oldest commit first.
    assert rec["commit_log"].index("feat: add config") < rec["commit_log"].index("fix: drop token")
    lane = next(l for l in routes.lane_catalog("panel", CFG) if l["id"] == "commit-hygiene")
    task = routes.build_lens_task(rec, lane, CFG)
    assert "=== COMMITS" in task and "history-only-marker" in task


def test_other_lenses_get_no_scope_block():
    rec = {"scope_name": "branch", "repo": "/r", "repo_name": "r", "diff": "x",
           "untracked": ["secret.key"], "commit_log": "LOG"}
    lane = next(l for l in routes.lane_catalog("panel", CFG) if l["id"] == "design")
    task = routes.build_lens_task(rec, lane, CFG)
    assert "UNTRACKED FILES" not in task and "=== COMMITS" not in task


def test_every_catalog_lens_file_exists():
    for mode in ("aspect", "panel"):
        for lane in routes.lane_catalog(mode, CFG):
            for name in [lane.get("lens")] + [s["lens"] for s in lane.get("chain") or []]:
                if name:
                    assert (routes._LENSES_DIR / f"{name}.md").is_file(), name


# ---------------------------------------------------------------------------
# HTTP surface
# ---------------------------------------------------------------------------

def test_run_honours_lane_selection_and_mixes_lens_lanes_in_aspect(monkeypatch, git_repo):
    _make_dirty(git_repo)
    fake = _fake_pool_new_signature(lambda task, model: _CLEAN)
    monkeypatch.setattr(routes, "review_pool", fake)
    monkeypatch.setattr(routes, "load_config", lambda: dict(CFG))
    req = _Req(body={"repo": git_repo, "scope": "working", "mode": "aspect",
                     "lanes": ["security", "wip-hygiene"]})
    payload = json.loads(_run(routes._handle_run_post(req, None)).body.decode())
    assert payload["mode"] == "aspect"
    assert [l["id"] for l in payload["lanes"]] == ["security", "wip-hygiene"]


def test_run_job_dispatches_lens_lane_through_lens_path(monkeypatch, git_repo):
    _make_dirty(git_repo)
    fake = _fake_pool_new_signature(lambda task, model: _CLEAN)
    monkeypatch.setattr(routes, "review_pool", fake)
    record = scope.build_scope(git_repo, "working")
    mode, lanes = routes.lanes_for_mode("working", "aspect", CFG)
    job = {"job_id": "j", "status": "queued", "mode": mode, "scope": "working",
           "repo": "r", "lanes": {}}
    monkeypatch.setattr(routes, "_persist_job", lambda job: None)
    _run(routes._run_job(job, record, lanes, CFG))
    tasks = [c["task"] for c in fake._calls]
    assert any("Work-in-progress hygiene lens" in t for t in tasks)
    assert job["lanes"]["wip-hygiene"]["status"] == "done"
    assert job["lanes"]["correctness"]["status"] == "done"


def test_run_rejects_bad_lanes(monkeypatch, git_repo):
    _make_dirty(git_repo)
    monkeypatch.setattr(routes, "load_config", lambda: dict(CFG))
    for bad in ("security", ["nope"], [1]):
        req = _Req(body={"repo": git_repo, "scope": "working", "lanes": bad})
        assert _run(routes._handle_run_post(req, None)).status == 400


def test_panel_endpoint_exposes_catalog_and_defaults(monkeypatch):
    monkeypatch.setattr(routes, "load_config", lambda: dict(CFG))
    body = json.loads(_run(routes._handle_panel(_Req(), None)).body.decode())
    assert {l["id"] for l in body["catalog"]["aspect"]} >= {"correctness", "wip-hygiene"}
    assert {l["id"] for l in body["catalog"]["panel"]} >= {"gpt-review", "compat"}
    assert body["lanes_by_scope"]["panel"]["staged"][0] == "commit-hygiene"


def test_ui_restore_keeps_only_valid_lane_choices():
    """The per-scope lens choice survives a page re-entry, and a corrupt saved
    blob cannot inject non-string lane ids (pickRestore guard, run in node)."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node not installed")
    src = open(os.path.join(_REPO_ROOT, "ui", "index.mjs"), encoding="utf-8").read()
    a = src.find("// ==== PURE-HELPERS-START")
    b = src.find("// ==== PURE-HELPERS-END")
    js = src[a:b] + (
        "const r1 = pickRestore({laneSel: {'working:aspect': ['security','wip-hygiene'],"
        " bad: [1], x: 'no'}});"
        "const r2 = pickRestore({laneSel: ['a']});"
        "console.log(JSON.stringify([r1.laneSel, r2.laneSel === undefined]));")
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [{"working:aspect": ["security", "wip-hygiene"]}, True]
