"""Tests for the Focus Report restyling + robust page-state restore (this task).

Two user complaints are covered:

1. Focus Report rendered as a bare white/serif iframe. The fix wraps the
   vendored sage_lib report fragment in a themed full HTML document
   (``reportSrcDoc``) whose ``<style>`` defines the report's CSS variables
   (``--text``/``--bg``/``--border``/``--muted``) from the resolved app theme,
   sets a system sans font + app background, and cards the rows with a
   severity-coloured border. These tests assert, by static inspection of
   ``ui/index.mjs``, that the stylesheet-injection helper exists, that both the
   dark and light theme token sets are present and applied, that the iframe is
   auto-sized (no fixed white box), and that a zero-findings empty state exists.

2. "I still lose everything when I move out and back in." The restore path is
   hardened with pure helpers (``snapshotResults`` / ``capSnapshot`` /
   ``pickRestore``) and a separate ``lrs.results.v1`` local cache used as a
   fallback when the backend cannot serve ``/jobs``. The pure helpers are
   EXTRACTED from ``ui/index.mjs`` (between PURE-HELPERS markers) and exercised
   with node in a subprocess — no DOM, no React, no kiro-cli. Static assertions
   confirm the wiring: restore applies saved state before the first render, the
   survey is cached + re-displayed, the tab is persisted, and ``/jobs`` failure
   degrades to the local snapshot.

Node is required for the runtime helper tests; if it is absent they skip (the
static-inspection tests still run and still fail a regression).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_UI = os.path.join(_REPO_ROOT, "ui", "index.mjs")


def _ui_source() -> str:
    with open(_UI, "r", encoding="utf-8") as fh:
        return fh.read()


# ---------------------------------------------------------------------------
# 1) Focus Report restyling — static inspection of ui/index.mjs
# ---------------------------------------------------------------------------

def test_report_srcdoc_helper_exists():
    src = _ui_source()
    assert "function reportSrcDoc(" in src, "themed srcdoc builder missing"
    # It must emit a full document (so html/body get a background + font), not
    # just drop the fragment raw.
    assert "<!DOCTYPE html>" in src
    assert "<style>" in src


def test_report_theme_tokens_present_and_applied():
    src = _ui_source()
    # both theme palettes defined
    assert "REPORT_THEME" in src
    assert re.search(r"dark:\s*{", src), "dark theme tokens missing"
    assert re.search(r"light:\s*{", src), "light theme tokens missing"
    # the report's own CSS variables must be defined by the injected stylesheet
    for var in ("--bg:", "--text:", "--muted:", "--border:"):
        assert var in src, f"injected stylesheet does not define {var}"
    # a system sans font stack is set (no Times serif default)
    assert "-apple-system" in src and "system-ui" in src
    # the srcdoc is built from the resolved theme, not a hard-coded one
    assert "reportSrcDoc(state.html, resolveTheme(state.themePref))" in src


def test_report_iframe_is_auto_height_no_fixed_white_box():
    src = _ui_source()
    # the old fixed min-height:420px white box is gone from the iframe rule
    assert "min-height:420px" not in src
    # the iframe height is fitted to the content on load
    assert "scrollHeight" in src
    assert "f.style.height" in src
    # same-origin is required to read the frame's document for measuring
    assert 'sandbox: "allow-same-origin"' in src


def test_zero_findings_empty_state():
    src = _ui_source()
    assert "reportempty" in src, "no empty-state element/class"
    assert "No findings" in src
    # the empty state reports files / bytes / lanes reviewed
    assert "diff byte" in src
    assert "lane" in src


def test_app_chrome_inherits_host_theme_tokens():
    """Regression for #18: the app's --lrs-* chrome palette must inherit the
    Issue Radar host semantic tokens (with the app's own hex as a fallback),
    not hard-code a single palette. The host theme switch is followed via
    data-theme; the colours themselves now come from the host where it defines
    them."""
    src = _ui_source()
    # Each chrome token references a host semantic variable with a hex fallback.
    for lrs_var, host_var in (
        ("--lrs-bg", "--bg"),
        ("--lrs-fg", "--text"),
        ("--lrs-muted", "--muted"),
        ("--lrs-panel", "--bg-elevated"),
        ("--lrs-border", "--border"),
        ("--lrs-accent", "--accent"),
    ):
        assert re.search(rf"{re.escape(lrs_var)}\s*:\s*var\(\s*{re.escape(host_var)}\s*,",
                         src), f"{lrs_var} must inherit host {host_var} with a fallback"
    # Accent-foreground follows the host too, so button text stays legible on
    # whatever the host paints the accent.
    assert "--lrs-accent-fg:var(--accent-fg," in src
    # Severity status colours have no host semantic equivalent and stay literal.
    assert "--lrs-red:#" in src and "--lrs-green:#" in src


# ---------------------------------------------------------------------------
# 2) Restore wiring — static inspection of ui/index.mjs
# ---------------------------------------------------------------------------

def test_restore_wiring():
    src = _ui_source()
    # separate results cache key
    assert 'LS_RESULTS_KEY = "lrs.results.v1"' in src
    # persist saves the active tab and the survey cache
    assert re.search(r"tab:\s*state\.tab", src), "tab not persisted"
    assert re.search(r"repos:\s*state\.repos", src), "survey list not persisted"
    # persist writes the results snapshot when a completed result is on screen
    assert "saveResultsSnapshot(snapshotResults(state))" in src
    # tab switch persists
    assert "state.tab = id; persist();" in src
    # restore applies saved state BEFORE any render that could persist empty
    # state over it: the first render() in restore() comes after the saved.*
    # assignments.
    m = re.search(r"async function restore\(\)\s*{(.*?)\n  }\n", src, re.S)
    assert m, "restore() not found"
    body = m.group(1)
    first_render = body.find("render();")
    first_saved = body.find("saved.")
    assert first_saved != -1 and first_render != -1
    assert first_saved < first_render, "saved state must be applied before first render"
    # /jobs failure falls back to the local snapshot
    assert "renderSnapshotFallback" in src
    assert "allowLocalFallback" in src


# ---------------------------------------------------------------------------
# 3) Pure helpers — extracted and run with node (no DOM / React / kiro-cli)
# ---------------------------------------------------------------------------

def _extract_pure_helpers() -> str:
    src = _ui_source()
    start = src.find("// ==== PURE-HELPERS-START")
    end = src.find("// ==== PURE-HELPERS-END")
    assert start != -1 and end != -1, "PURE-HELPERS markers missing"
    return src[start:end]


def _run_node(js: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    base = os.path.join(_REPO_ROOT, ".pytest_tmp")
    os.makedirs(base, exist_ok=True)
    d = tempfile.mkdtemp(prefix="rss_", dir=base)
    try:
        path = os.path.join(d, "t.mjs")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(_extract_pure_helpers())
            fh.write("\n")
            fh.write(js)
        out = subprocess.run([node, path], capture_output=True, text=True)
        assert out.returncode == 0, f"node failed: {out.stderr}\n{out.stdout}"
        return json.loads(out.stdout.strip().splitlines()[-1])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_pick_restore_guards_types():
    res = _run_node(
        "const good = pickRestore({themePref:'dark', parent:'/x', scope:'branch',"
        " tab:'ndjson', jobId:'j1', accepted:{a:true}, repos:[{path:'/x/r'}]});"
        "const bad = pickRestore({themePref:42, parent:null, accepted:'nope', repos:'no'});"
        "const empty = pickRestore(null);"
        "console.log(JSON.stringify({good, bad, empty}));"
    )
    assert res["good"]["themePref"] == "dark"
    assert res["good"]["scope"] == "branch"
    assert res["good"]["tab"] == "ndjson"
    assert res["good"]["jobId"] == "j1"
    assert res["good"]["accepted"] == {"a": True}
    assert res["good"]["repos"] == [{"path": "/x/r"}]
    # bad types are dropped, never applied
    assert "themePref" not in res["bad"]
    assert "parent" not in res["bad"]
    assert "accepted" not in res["bad"]
    assert "repos" not in res["bad"]
    assert res["empty"] == {}


def test_snapshot_results_shape():
    res = _run_node(
        "const s = snapshotResults({"
        "  job:{job_id:'j9', file_count:3, diff_bytes:1200, lanes:[{},{}]},"
        "  repo:{path:'/r'}, scope:'staged', mode:'panel', tab:'report',"
        "  findings:[{file:'a.py', severity:'red'}], html:'<div>x</div>', accepted:{k:true}"
        "});"
        "console.log(JSON.stringify(s));"
    )
    assert res["jobId"] == "j9"
    assert res["repoPath"] == "/r"
    assert res["scope"] == "staged"
    assert res["mode"] == "panel"
    assert res["fileCount"] == 3
    assert res["diffBytes"] == 1200
    assert res["laneCount"] == 2
    assert res["findings"] == [{"file": "a.py", "severity": "red"}]
    assert res["html"] == "<div>x</div>"
    assert res["accepted"] == {"k": True}
    assert isinstance(res["savedAt"], int)


def test_cap_snapshot_sheds_html_then_snippets_then_truncates():
    # small snapshot: unchanged
    small = _run_node(
        "const s = capSnapshot({html:'x', findings:[{file:'a'}]}, 512*1024);"
        "console.log(JSON.stringify(s));"
    )
    assert small["html"] == "x"
    assert "_capped" not in small

    # html is the first thing shed when over cap
    huge_html = _run_node(
        "const s = capSnapshot({html:'H'.repeat(5000), findings:[{file:'a'}]}, 1000);"
        "console.log(JSON.stringify(s));"
    )
    assert huge_html["html"] == ""
    assert huge_html["_capped"] == "html"
    assert huge_html["findings"] == [{"file": "a"}]

    # if findings snippets still overflow, they are stripped next
    snippet = _run_node(
        "const findings = Array.from({length:5}, (_,i) => "
        "({file:'f'+i, headline:'h', snippet:'S'.repeat(1000)}));"
        "const s = capSnapshot({html:'', findings}, 1500);"
        "console.log(JSON.stringify(s));"
    )
    assert snippet["_capped"] in ("snippets", "truncated")
    for f in snippet["findings"]:
        assert "snippet" not in f

    # last resort: truncate the findings list, recording how many were dropped
    trunc = _run_node(
        "const findings = Array.from({length:50}, (_,i) => "
        "({file:'f'+i, headline:'H'.repeat(200)}));"
        "const s = capSnapshot({html:'', findings}, 800);"
        "console.log(JSON.stringify(s));"
    )
    assert trunc["_capped"] == "truncated"
    assert len(trunc["findings"]) < 50
    assert trunc["_droppedFindings"] == 50 - len(trunc["findings"])


def test_cap_snapshot_never_throws_on_weird_input():
    res = _run_node(
        "let ok = true;"
        "try { capSnapshot({}, 10); capSnapshot({findings:null, html:null}, 10); }"
        "catch (e) { ok = false; }"
        "console.log(JSON.stringify({ok}));"
    )
    assert res["ok"] is True
