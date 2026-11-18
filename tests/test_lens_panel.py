#!/usr/bin/env python3
"""Tests for the cross-model LENS PANEL in backend/routes.py.

Covers, without ever needing kiro-cli:
  * lane layout per scope + mode (aspect vs panel; panel offered for staged/branch,
    not working; branch default is panel)
  * the vendored lenses/ dir + NOTICE exist and carry the attribution
  * a lens prompt carries the untrusted-data fence, the repo path, the JSON output
    contract, and the added "verdict" field
  * model-map routing — each panel lane is dispatched with its family's configured
    model (Claude lanes on the claude model, GPT lanes on the gpt model)
  * discovery -> validate chaining: the validate step receives the discovery
    findings and its kept/dropped result is what the lane reports (dropped
    candidates preserved, not lost)
  * a failed/unparsed discovery lane SKIPS its validate step (status "skipped")
  * block-adjudication runs only over red findings and is skipped when none
  * panel verdict logic (BLOCK on a validated red; else CONCERNS; else PASS)

Temp git repos are git-init'd under the source tree (.pytest_tmp, gitignored),
never under the sandbox scratch dir, and always with user.name/email set.
The reviewing itself is faked — a canned-response dispatcher, no ACP runtime.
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
# temp git repo (branch scope) — under the source tree, gitignored
# ---------------------------------------------------------------------------

def _run(repo: str, *args: str) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True, env=env)


@pytest.fixture
def branch_repo():
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="lens_", dir=base)
    try:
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
            fh.write("import os\nAPI_KEY = 'sk-hardcoded'\nprint(API_KEY)\n")
        _run(d, "add", "new.py")
        _run(d, "commit", "-q", "-m", "add new.py with a secret")
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# lens files + NOTICE
# ---------------------------------------------------------------------------

def test_lenses_dir_and_notice_exist():
    d = routes._LENSES_DIR
    assert d.is_dir()
    notice = d / "NOTICE"
    assert notice.is_file()
    text = notice.read_text(encoding="utf-8")
    # Apache-2.0 attribution + source repo + the pinned commit.
    assert "Apache License" in text
    assert "kirodotdev/KiroCrew" in text
    assert "7fc91d6e0" in text


def test_all_referenced_lens_files_present():
    # Every lens named by a panel lane or a chain step must have a file.
    names = set()
    for lane in routes._PANEL_LANES + routes._SCOPE_LENS_LANES:
        names.add(lane["lens"])
        for step in lane["chain"]:
            names.add(step["lens"])
    for name in names:
        assert (routes._LENSES_DIR / f"{name}.md").is_file(), name


# ---------------------------------------------------------------------------
# lane layout per scope + mode
# ---------------------------------------------------------------------------

def test_working_defaults_aspect_but_explicit_panel_runs_panel():
    # No mode given on working -> aspect lanes (the cheap default).
    mode_default, lanes_default = routes.lanes_for_mode("working", "", routes.DEFAULT_CONFIG)
    assert mode_default == "aspect"
    # The working aspect lanes + the working-tree lens lane.
    assert [l["id"] for l in lanes_default] == ["correctness", "security", "wip-hygiene"]
    # An EXPLICIT panel request on working now runs the panel (bug 2 fix).
    mode_panel, lanes_panel = routes.lanes_for_mode("working", "panel", routes.DEFAULT_CONFIG)
    assert mode_panel == "panel"
    assert lanes_panel and all("lens" in l for l in lanes_panel)
    assert "working" in routes.PANEL_SCOPES


def test_branch_default_mode_is_panel():
    mode, lanes = routes.lanes_for_mode("branch", "", routes.DEFAULT_CONFIG)
    assert mode == "panel"
    ids = [l["id"] for l in lanes]
    assert ids == ["design", "security-scope", "claude-discovery", "gpt-review", "compat"]


def test_staged_panel_selectable_but_aspect_default():
    # staged default is aspect...
    mode_default, _ = routes.lanes_for_mode("staged", "", routes.DEFAULT_CONFIG)
    assert mode_default == "aspect"
    # ...and panel is available when explicitly requested.
    mode_panel, lanes = routes.lanes_for_mode("staged", "panel", routes.DEFAULT_CONFIG)
    assert mode_panel == "panel"
    assert len(lanes) == 4


def test_aspect_mode_still_available_for_branch():
    mode, lanes = routes.lanes_for_mode("branch", "aspect", routes.DEFAULT_CONFIG)
    assert mode == "aspect"
    assert len(lanes) == 5  # the branch aspect lanes (incl. design)


def test_panel_lanes_carry_model_and_chain():
    lanes = routes.panel_lanes(routes.DEFAULT_CONFIG)
    by_id = {l["id"]: l for l in lanes}
    # Claude lanes on the claude model, GPT lane on the gpt model.
    assert by_id["design"]["model"] == "claude-opus-5"
    assert by_id["security-scope"]["model"] == "claude-opus-5"
    assert by_id["claude-discovery"]["model"] == "claude-opus-5"
    assert by_id["gpt-review"]["model"] == "gpt-5.6-terra"
    # Chains: claude-discovery -> validate; gpt-review -> falsify -> adjudicate.
    assert [s["id"] for s in by_id["claude-discovery"]["chain"]] == ["claude-validate"]
    assert [s["id"] for s in by_id["gpt-review"]["chain"]] == \
        ["gpt-falsify", "gpt-adjudicate"]


def test_panel_model_map_config_override():
    cfg = dict(routes.DEFAULT_CONFIG)
    cfg["panel_models"] = {"claude": "claude-sonnet-5", "gpt": "gpt-5.6-sol"}
    mm = routes.panel_model_map(cfg)
    assert mm == {"claude": "claude-sonnet-5", "gpt": "gpt-5.6-sol"}
    # A half-edited map falls back to the default for the missing family.
    cfg["panel_models"] = {"claude": "claude-sonnet-5"}
    mm2 = routes.panel_model_map(cfg)
    assert mm2["claude"] == "claude-sonnet-5"
    assert mm2["gpt"] == "gpt-5.6-terra"


def test_model_rate_static_fallback():
    # Static table always answers for the documented models.
    assert routes._STATIC_MODEL_RATES["gpt-5.6-sol"] == 4.4
    assert routes._STATIC_MODEL_RATES["gpt-5.6-terra"] == 2.2
    # sol is exactly 2x terra (the documented cost relationship).
    assert routes._STATIC_MODEL_RATES["gpt-5.6-sol"] == \
        2 * routes._STATIC_MODEL_RATES["gpt-5.6-terra"]


# ---------------------------------------------------------------------------
# lens prompt shape
# ---------------------------------------------------------------------------

def _rec(scope_name="branch"):
    return {"scope_name": scope_name, "repo_name": "r", "repo": "/abs/path/to/r",
            "branch": "feature/x", "description": "did a thing",
            "diff": "diff --git a/x b/x\n+secret", "base": "main", "head": "HEAD",
            "files": [{"path": "x", "diff": "+secret"}],
            "depth": scope.depth_for(scope_name)}


def test_lens_prompt_carries_fence_repo_path_contract_and_verdict():
    rec = _rec()
    lane = routes.panel_lanes(routes.DEFAULT_CONFIG)[0]  # design lens
    task = routes.build_lens_task(rec, lane, routes.DEFAULT_CONFIG)
    # Untrusted-data fence around the diff.
    assert routes._FENCE_OPEN in task
    assert routes._FENCE_CLOSE in task
    assert routes._HARDENING_PREAMBLE in task
    # The absolute repo path + read-only context line.
    assert "/abs/path/to/r" in task
    assert "read-only" in task
    # The JSON output contract with the added verdict field.
    assert '"verdict": "BLOCK|CONCERNS|PASS"' in task
    assert '"findings"' in task
    assert "single JSON object" in task
    # The lens body method is present (first-principles owns the change inventory).
    assert "CHANGE INVENTORY" in task or "change inventory" in task.lower()


def test_validate_step_prompt_injects_prior_findings_fenced():
    rec = _rec()
    lane = next(l for l in routes.panel_lanes(routes.DEFAULT_CONFIG)
                if l["id"] == "claude-discovery")
    step = lane["chain"][0]  # claude-validate
    prior = [{"severity": "red", "headline": "a candidate", "file": "new.py"}]
    task = routes.build_lens_task(rec, step, routes.DEFAULT_CONFIG, prior_findings=prior)
    assert "CANDIDATE FINDINGS" in task
    assert "a candidate" in task
    # Prior findings are fenced as untrusted evidence.
    assert routes._FENCE_OPEN in task


# ---------------------------------------------------------------------------
# fake dispatcher — no kiro-cli; records the model each task was dispatched with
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
    """Fake review_pool. ``responder(task, model)`` returns the raw output string
    (or an Exception to raise). ``dispatched`` optionally records (needle, model)
    pairs so a test can assert model routing."""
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

    class ReviewRuntimeUnavailable(RuntimeError):
        pass

    mod.runtime_preflight = runtime_preflight
    mod.get_pool = get_pool
    mod.make_sync_dispatch = make_sync_dispatch
    mod.ReviewRuntimeUnavailable = ReviewRuntimeUnavailable
    mod._pool = pool
    return mod


def _obj(verdict, findings, dropped=None):
    d = {"verdict": verdict, "findings": findings,
         "counts": {"red": sum(1 for f in findings if f.get("severity") == "red"),
                    "yellow": sum(1 for f in findings if f.get("severity") == "yellow")}}
    if dropped is not None:
        d["dropped"] = dropped
    return json.dumps(d)


def _panel_job(scope_name="branch"):
    lanes = routes.panel_lanes(routes.DEFAULT_CONFIG)
    job = {"job_id": "lensjob", "status": "queued", "mode": "panel",
           "scope": scope_name, "repo": "r", "lanes": {}}
    for lane in lanes:
        st = routes._lane_state(lane, "queued")
        st.update({"family": lane.get("family"), "model": lane.get("model", ""),
                   "rate": lane.get("rate"), "verdict": "", "dropped": [], "steps": []})
        job["lanes"][lane["id"]] = st
    return job, lanes


def _drain_jobs():
    routes._JOBS.clear()
    routes._JOBS_ORDER.clear()


# ---------------------------------------------------------------------------
# model-map routing
# ---------------------------------------------------------------------------

def test_panel_dispatches_each_lane_with_its_model(monkeypatch, branch_repo):
    _drain_jobs()
    dispatched: list[dict] = []

    def responder(task, model):
        return _obj("PASS", [])

    fake = _make_fake_review_pool(responder, dispatched=dispatched)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    job, lanes = _panel_job()
    asyncio.run(routes._run_job(job, record, lanes, cfg))

    # Map each lane's lens marker -> the model it was dispatched with.
    # first-principles + security-scope + opus-discovery -> claude model.
    # gpt-review -> gpt model. (validate/falsify only run on non-empty upstream.)
    models_by_lens = {}
    for d in dispatched:
        if "first-principles" in d["task"] or "FIRST-PRINCIPLES" in d["task"]:
            models_by_lens["design"] = d["model"]
        elif "which legitimate operations" in d["task"].lower():
            models_by_lens["security"] = d["model"]
        elif "DISCOVERY half" in d["task"]:
            models_by_lens["discovery"] = d["model"]
        elif "code reviewer" in d["task"] and "SEMANTIC RESIDUE" in d["task"]:
            models_by_lens["gpt"] = d["model"]
    assert models_by_lens.get("design") == "claude-opus-5"
    assert models_by_lens.get("security") == "claude-opus-5"
    assert models_by_lens.get("discovery") == "claude-opus-5"
    assert models_by_lens.get("gpt") == "gpt-5.6-terra"


# ---------------------------------------------------------------------------
# discovery -> validate chaining (find then disprove), dropped preserved
# ---------------------------------------------------------------------------

def test_discovery_validate_chain_keeps_and_drops(monkeypatch, branch_repo):
    _drain_jobs()

    def responder(task, model):
        # Discovery finds two candidates.
        if "DISCOVERY half" in task:
            return _obj("CONCERNS", [
                {"severity": "red", "file": "new.py", "line": 2,
                 "headline": "hardcoded secret", "dimension": "Security"},
                {"severity": "yellow", "file": "new.py", "line": 3,
                 "headline": "print leftover", "dimension": "Readability"},
            ])
        # Validate keeps the secret, drops the print.
        if "VALIDATION half" in task:
            assert "hardcoded secret" in task  # received the candidates
            return _obj("BLOCK",
                        [{"severity": "red", "file": "new.py", "line": 2,
                          "headline": "hardcoded secret", "dimension": "Security"}],
                        dropped=[{"headline": "print leftover",
                                  "reason": "style — owned by a linter"}])
        # every other lane clean
        return _obj("PASS", [])

    fake = _make_fake_review_pool(responder)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    job, lanes = _panel_job()
    asyncio.run(routes._run_job(job, record, lanes, cfg))

    lane = job["lanes"]["claude-discovery"]
    assert lane["status"] == "done"
    # The lane reports the validate step's SURVIVORS.
    heads = {f["headline"] for f in lane["findings"]}
    assert heads == {"hardcoded secret"}
    # Survivor is marked validated.
    assert lane["findings"][0].get("validated") is True
    # The dropped candidate is preserved on the lane and on the job.
    assert any(d["headline"] == "print leftover" for d in lane["dropped"])
    assert any(d["headline"] == "print leftover" for d in job["dropped"])
    # Two steps recorded, both done.
    assert [s["status"] for s in lane["steps"]] == ["done", "done"]


def test_failed_discovery_skips_validate(monkeypatch, branch_repo):
    _drain_jobs()

    def responder(task, model):
        if "DISCOVERY half" in task:
            return "I could not produce JSON, here is some prose about the code."
        return _obj("PASS", [])

    fake = _make_fake_review_pool(responder)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    job, lanes = _panel_job()
    asyncio.run(routes._run_job(job, record, lanes, cfg))

    lane = job["lanes"]["claude-discovery"]
    # Discovery unparsed -> validate skipped.
    assert lane["steps"][0]["status"] == "unparsed"
    assert lane["steps"][1]["status"] == "skipped"
    assert "upstream" in lane["steps"][1]["error"]


def test_adjudication_skipped_when_no_red(monkeypatch, branch_repo):
    _drain_jobs()

    def responder(task, model):
        # GPT review finds one YELLOW; falsify keeps it; no red -> adjudicate skips.
        if "SEMANTIC RESIDUE" in task and "code reviewer" in task and \
                "FALSIFICATION" not in task:
            return _obj("CONCERNS", [
                {"severity": "yellow", "file": "new.py", "line": 3,
                 "headline": "minor nit", "dimension": "Readability"}])
        if "FALSIFICATION" in task:
            return _obj("CONCERNS", [
                {"severity": "yellow", "file": "new.py", "line": 3,
                 "headline": "minor nit", "dimension": "Readability"}], dropped=[])
        return _obj("PASS", [])

    fake = _make_fake_review_pool(responder)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    job, lanes = _panel_job()
    asyncio.run(routes._run_job(job, record, lanes, cfg))

    lane = job["lanes"]["gpt-review"]
    step_ids = {s["id"]: s for s in lane["steps"]}
    assert step_ids["gpt-falsify"]["status"] == "done"
    assert step_ids["gpt-adjudicate"]["status"] == "skipped"
    assert "no red" in step_ids["gpt-adjudicate"]["error"]


def test_adjudication_runs_over_red(monkeypatch, branch_repo):
    _drain_jobs()

    def responder(task, model):
        if "SEMANTIC RESIDUE" in task and "code reviewer" in task and \
                "FALSIFICATION" not in task and "ADJUDICATOR" not in task:
            return _obj("BLOCK", [
                {"severity": "red", "file": "new.py", "line": 2,
                 "headline": "sql injection", "dimension": "Security"}])
        if "FALSIFICATION" in task:
            return _obj("BLOCK", [
                {"severity": "red", "file": "new.py", "line": 2,
                 "headline": "sql injection", "dimension": "Security"}], dropped=[])
        if "ADJUDICATOR" in task:
            # Uphold the block.
            return _obj("BLOCK", [
                {"severity": "red", "file": "new.py", "line": 2,
                 "headline": "sql injection", "dimension": "Security"}])
        return _obj("PASS", [])

    fake = _make_fake_review_pool(responder)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    job, lanes = _panel_job()
    asyncio.run(routes._run_job(job, record, lanes, cfg))

    lane = job["lanes"]["gpt-review"]
    step_ids = {s["id"]: s for s in lane["steps"]}
    assert step_ids["gpt-adjudicate"]["status"] == "done"
    # The lane's final finding is red (upheld).
    assert any(f["severity"] == "red" for f in lane["findings"])


# ---------------------------------------------------------------------------
# panel verdict logic
# ---------------------------------------------------------------------------

def test_panel_verdict_block_on_validated_red():
    lane_states = [
        {"verdict": "PASS", "findings": []},
        {"verdict": "BLOCK", "findings": [{"severity": "red", "validated": True}]},
    ]
    assert routes.panel_verdict(lane_states) == "BLOCK"


def test_panel_verdict_concerns_when_findings_no_block():
    lane_states = [
        {"verdict": "CONCERNS", "findings": [{"severity": "yellow"}]},
        {"verdict": "PASS", "findings": []},
    ]
    assert routes.panel_verdict(lane_states) == "CONCERNS"


def test_panel_verdict_pass_when_clean():
    lane_states = [
        {"verdict": "PASS", "findings": []},
        {"verdict": "PASS", "findings": []},
    ]
    assert routes.panel_verdict(lane_states) == "PASS"


def test_panel_verdict_block_requires_red_not_just_verdict():
    # A lane that says BLOCK but carries only a yellow does not force panel BLOCK.
    lane_states = [{"verdict": "BLOCK", "findings": [{"severity": "yellow"}]}]
    assert routes.panel_verdict(lane_states) == "CONCERNS"


def test_full_panel_run_verdict_and_merge(monkeypatch, branch_repo):
    _drain_jobs()

    def responder(task, model):
        # Discovery -> validate keeps a red secret (validated); everything else clean.
        if "DISCOVERY half" in task:
            return _obj("BLOCK", [
                {"severity": "red", "file": "new.py", "line": 2,
                 "headline": "hardcoded secret", "dimension": "Security"}])
        if "VALIDATION half" in task:
            return _obj("BLOCK", [
                {"severity": "red", "file": "new.py", "line": 2,
                 "headline": "hardcoded secret", "dimension": "Security"}], dropped=[])
        return _obj("PASS", [])

    fake = _make_fake_review_pool(responder)
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    job, lanes = _panel_job()
    asyncio.run(routes._run_job(job, record, lanes, cfg))

    assert job["status"] == "done"
    assert job["panel_verdict"] == "BLOCK"
    # The merged, validated finding is present.
    assert any(f["headline"] == "hardcoded secret" for f in job["findings"])
    # Batch opened and closed exactly once.
    assert fake._pool.begin_calls == 1
    assert fake._pool.end_calls == 1


def test_panel_preflight_unavailable_fails_fast(monkeypatch, branch_repo):
    _drain_jobs()
    fake = _make_fake_review_pool(lambda t, m: _obj("PASS", []),
                                  preflight="no kiro-cli on this host")
    monkeypatch.setattr(routes, "review_pool", fake)

    cfg = routes.load_config()
    record = scope.build_scope(branch_repo, "branch")
    job, lanes = _panel_job()
    asyncio.run(routes._run_job(job, record, lanes, cfg))

    assert job["status"] == "failed"
    assert "no kiro-cli" in job["error"]
    assert fake._pool.begin_calls == 0


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
