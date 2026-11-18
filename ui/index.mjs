// Local Review Sage — dashboard page (ESM).
//
// Flow: pick parent folder -> list repos -> pick repo -> pick scope
//       (working/staged/branch) -> Run -> Focus Report -> NDJSON -> coordinated
//       fix plan.
//
// HOST CONTRACT (verified against KiroCrew source
// website/src/components/AppHost.tsx): the dashboard app host does
// `lazy(() => import(bundlePath))` and renders the imported module's DEFAULT
// EXPORT as a React component (`<LazyApp />`). It does NOT call a `mount()`
// entry with a DOM element — the `mountFunction`/`entryPoint` fields in the
// Python manifest are ignored by the front-end. Rendering the old
// `mount(container)` as a component made React invoke it with a props object,
// so `container.appendChild` was `props.appendChild` = undefined, which is the
// "container.appendChild is not a function" runtime error.
//
// So the default export is now a React component (`LocalReviewSage`) that
// creates a host `<div>` via a ref and runs the SAME imperative DOM builder
// (`mount`) into it in a `useEffect`, cleaning up on unmount. All flows, scopes,
// fetches, the theme switch, NDJSON export and the coordinated fix plan are
// unchanged — only the entry shape changed. React + react/jsx-runtime are
// imported with the exact specifiers the working `canvas` app uses; both are
// provided by the host's shared-module import map, so they resolve standalone.
//
// Theme: follows the HOST theme via CSS variables (the user's default is dark),
// with an explicit Auto/Dark/Light switch. Every fetch checks `r.ok` and
// surfaces the error inline.

import { useRef, useEffect } from "react";
import { jsx as _jsx } from "react/jsx-runtime";

const API = "/api/apps/local-review-sage";

// Conventional Commit types offered in the decision step's dropdown. MUST match
// backend/routes.py COMMIT_TYPES (feat/fix first — the common cases).
const COMMIT_TYPES = ["feat", "fix", "chore", "docs", "refactor", "test",
  "perf", "build", "ci", "style", "revert"];

const SCOPES = [
  { id: "working", label: "Working tree",
    hint: "tracked-but-uncommitted (git diff HEAD) — light: correctness only" },
  { id: "staged", label: "Staged / unpushed",
    hint: "local commits vs upstream — medium: 9 dims + message fidelity" },
  { id: "branch", label: "Whole branch",
    hint: "feature branch vs its origin — deep: 10 dims incl. design" },
];

// --- small DOM helpers -------------------------------------------------------
function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "style") n.setAttribute("style", v);
    else if (k === "class") n.className = v;
    else if (k.startsWith("on") && typeof v === "function") n.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined) n.setAttribute(k, String(v));
  }
  for (const kid of kids) {
    if (kid == null) continue;
    n.appendChild(typeof kid === "string" ? document.createTextNode(kid) : kid);
  }
  return n;
}

async function api(path, opts) {
  let r;
  try {
    r = await fetch(API + path, opts);
  } catch (e) {
    throw new Error("network error: " + (e && e.message ? e.message : e));
  }
  const ct = r.headers.get("content-type") || "";
  const isJson = ct.includes("application/json");
  const payload = isJson ? await r.json().catch(() => ({})) : await r.text();
  if (!r.ok) {
    const msg = isJson ? (payload.error || JSON.stringify(payload)) : String(payload).slice(0, 400);
    const err = new Error(msg || ("request failed: " + r.status));
    err.status = r.status;
    err.payload = payload;
    throw err;
  }
  return payload;
}

const STYLE = `
.lrs { font: 13.5px/1.55 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,"Segoe UI",Roboto,sans-serif;
       color: var(--lrs-fg); background: var(--lrs-bg); padding: 20px 22px; min-height: 100%; box-sizing: border-box; }
/* Inherit the Issue Radar host theme tokens where the host defines them, and keep the
   app's own hex values as fallbacks so it still renders correctly outside a themed host.
   Severity colours (red/yellow/green) have no host semantic equivalent and stay literal. */
.lrs[data-theme="dark"]  { --lrs-bg:var(--bg,#0b0d10); --lrs-fg:var(--text,#e6e8eb); --lrs-muted:var(--muted,#8b929c); --lrs-panel:var(--bg-elevated,#14171c); --lrs-border:var(--border,#242a31); --lrs-accent:var(--accent,#0A84FF); --lrs-accent-fg:var(--accent-fg,#fff); --lrs-red:#FF453A; --lrs-yellow:#FF9F0A; --lrs-green:#30D158; }
.lrs[data-theme="light"] { --lrs-bg:var(--bg,#ffffff); --lrs-fg:var(--text,#1c1e21); --lrs-muted:var(--muted,#6b7178); --lrs-panel:var(--bg-elevated,#f6f7f9); --lrs-border:var(--border,#e3e6ea); --lrs-accent:var(--accent,#0A84FF); --lrs-accent-fg:var(--accent-fg,#fff); --lrs-red:#FF3B30; --lrs-yellow:#FF9500; --lrs-green:#34C759; }
.lrs h1 { font-size: 19px; font-weight: 650; margin: 0 0 2px; letter-spacing: -0.01em; }
.lrs .sub { color: var(--lrs-muted); font-size: 12.5px; margin: 0 0 18px; }
.lrs .row { display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
.lrs .panel { background: var(--lrs-panel); border:1px solid var(--lrs-border); border-radius:12px; padding:14px 16px; margin:0 0 14px; }
.lrs label.fld { display:block; font-size:11px; font-weight:600; text-transform:uppercase; letter-spacing:.06em; color:var(--lrs-muted); margin:0 0 5px; }
.lrs input[type=text], .lrs select { background:var(--lrs-bg); color:var(--lrs-fg); border:1px solid var(--lrs-border); border-radius:8px; padding:7px 10px; font:inherit; min-width:280px; }
.lrs button { background:var(--lrs-accent); color:var(--lrs-accent-fg,#fff); border:0; border-radius:8px; padding:7px 14px; font:inherit; font-weight:600; cursor:pointer; }
.lrs button.ghost { background:transparent; color:var(--lrs-fg); border:1px solid var(--lrs-border); }
.lrs button:disabled { opacity:.5; cursor:not-allowed; }
.lrs .repo { display:flex; justify-content:space-between; align-items:flex-start; padding:10px 12px; border:1px solid var(--lrs-border); border-radius:9px; margin:6px 0; cursor:pointer; }
.lrs .repo:hover { border-color: var(--lrs-accent); }
.lrs .repo.sel { border-color: var(--lrs-accent); box-shadow:0 0 0 1px var(--lrs-accent) inset; }
.lrs .repo .b { color:var(--lrs-muted); font-family:ui-monospace,Menlo,monospace; font-size:11.5px; }
.lrs .repo .scopecount { color:var(--lrs-fg); font-size:11.5px; font-weight:600; margin-top:4px; }
.lrs .scope-starts { display:flex; gap:8px; flex-wrap:wrap; margin-top:7px; }
.lrs button.scope-start { background:transparent; color:var(--lrs-accent); border:1px solid var(--lrs-accent); border-radius:8px; padding:5px 11px; font:inherit; font-size:12px; font-weight:600; cursor:pointer; }
.lrs button.scope-start:hover { background:var(--lrs-accent); color:var(--lrs-accent-fg,#fff); }
.lrs button.scope-start:focus-visible { outline:2px solid var(--lrs-accent); outline-offset:2px; }
.lrs button.scope-start:disabled { background:transparent; color:var(--lrs-muted); border-color:var(--lrs-border); cursor:not-allowed; }
.lrs button.scope-start:disabled:hover { background:transparent; color:var(--lrs-muted); }
.lrs .scope { border:1px solid var(--lrs-border); border-radius:9px; padding:9px 12px; margin:6px 0; cursor:pointer; }
.lrs .scope.sel { border-color:var(--lrs-accent); box-shadow:0 0 0 1px var(--lrs-accent) inset; }
.lrs .scope .h { font-weight:600; }
.lrs .scope .hint { color:var(--lrs-muted); font-size:11.5px; }
.lrs .err { color:#fff; background:var(--lrs-red); border-radius:8px; padding:8px 12px; margin:10px 0; white-space:pre-wrap; }
.lrs .tabs { display:flex; gap:6px; margin:14px 0 10px; }
.lrs .tab { padding:6px 12px; border:1px solid var(--lrs-border); border-radius:8px; cursor:pointer; font-size:12px; }
.lrs .tab.sel { background:var(--lrs-accent); color:var(--lrs-accent-fg,#fff); border-color:var(--lrs-accent); }
.lrs pre { background:var(--lrs-panel); border:1px solid var(--lrs-border); border-radius:8px; padding:12px; overflow:auto; font:11.5px/1.5 ui-monospace,Menlo,monospace; white-space:pre-wrap; }
.lrs .muted { color:var(--lrs-muted); }
.lrs .themebtns { margin-left:auto; display:flex; gap:4px; }
.lrs .themebtns .tb { font-size:11px; padding:4px 9px; }
.lrs iframe.report { width:100%; border:1px solid var(--lrs-border); border-radius:10px; background:var(--lrs-bg); display:block; }
.lrs .reportempty { border:1px solid var(--lrs-border); border-radius:10px; background:var(--lrs-panel); padding:22px 18px; text-align:center; }
.lrs .reportempty .big { font-size:15px; font-weight:650; color:var(--lrs-green); margin:0 0 4px; }
.lrs .reportempty .det { color:var(--lrs-muted); font-size:12.5px; }
.lrs .finding { border:1px solid var(--lrs-border); border-radius:10px; margin:8px 0; padding:10px 12px; background:var(--lrs-panel); }
.lrs .finding.rejected { opacity:.5; }
.lrs .finding .fhead { display:flex; gap:10px; align-items:flex-start; }
.lrs .finding .sev { font-weight:700; font-size:11px; text-transform:uppercase; letter-spacing:.05em; border-radius:6px; padding:2px 7px; white-space:nowrap; }
.lrs .finding .sev.red { background:var(--lrs-red); color:#fff; }
.lrs .finding .sev.yellow { background:var(--lrs-yellow); color:#1c1e21; }
.lrs .finding .fmeta { color:var(--lrs-muted); font-family:ui-monospace,Menlo,monospace; font-size:11px; margin-top:3px; }
.lrs .finding .fbody { font-size:12.5px; margin-top:4px; }
.lrs .finding .factions { display:flex; gap:6px; margin-top:8px; flex-wrap:wrap; }
.lrs .finding button.mini { background:transparent; color:var(--lrs-fg); border:1px solid var(--lrs-border); border-radius:7px; padding:4px 10px; font:inherit; font-size:11.5px; font-weight:600; cursor:pointer; }
.lrs .finding button.mini:hover { border-color:var(--lrs-accent); color:var(--lrs-accent); }
.lrs .finding button.mini:focus-visible { outline:2px solid var(--lrs-accent); outline-offset:2px; }
.lrs .acceptctl { display:flex; gap:12px; align-items:center; flex-wrap:wrap; margin:2px 0 10px; }
.lrs .acceptctl .count { font-weight:600; }
.lrs label.acc { display:flex; gap:6px; align-items:center; cursor:pointer; font-size:12px; user-select:none; }
.lrs label.acc input { width:15px; height:15px; accent-color:var(--lrs-accent); cursor:pointer; }
.lrs .codeview { margin-top:8px; border:1px solid var(--lrs-border); border-radius:8px; overflow:hidden; }
.lrs .codeview .cvhead { background:var(--lrs-bg); padding:5px 10px; font-family:ui-monospace,Menlo,monospace; font-size:11px; color:var(--lrs-muted); border-bottom:1px solid var(--lrs-border); }
.lrs table.code { width:100%; border-collapse:collapse; font:11.5px/1.5 ui-monospace,Menlo,monospace; }
.lrs table.code td { padding:0 8px; white-space:pre; vertical-align:top; }
.lrs table.code td.ln { text-align:right; color:var(--lrs-muted); user-select:none; width:1%; border-right:1px solid var(--lrs-border); background:var(--lrs-bg); }
.lrs table.code tr.hit td { background:rgba(255,159,10,.18); }
.lrs table.code tr.hit td.ln { color:var(--lrs-yellow); font-weight:700; }
.lrs .explainbox { margin-top:8px; border:1px solid var(--lrs-border); border-radius:8px; padding:10px 12px; background:var(--lrs-bg); }
.lrs .explainbox .ans { white-space:pre-wrap; font-size:12.5px; line-height:1.6; }
.lrs .explainbox .qa { border-top:1px solid var(--lrs-border); margin-top:8px; padding-top:8px; }
.lrs .explainbox textarea { width:100%; background:var(--lrs-panel); color:var(--lrs-fg); border:1px solid var(--lrs-border); border-radius:7px; padding:7px 9px; font:inherit; font-size:12px; box-sizing:border-box; }
.lrs .spin { color:var(--lrs-accent); font-size:12px; }
.lrs .statusbar { position:sticky; top:0; z-index:5; display:flex; gap:10px; align-items:center; margin:0 0 14px; padding:8px 12px; border:1px solid var(--lrs-border); border-radius:10px; background:var(--lrs-panel); font-size:12.5px; }
.lrs .statusbar .dot { width:9px; height:9px; border-radius:50%; flex:none; background:var(--lrs-muted); }
.lrs .statusbar.busy .dot { background:var(--lrs-accent); animation:lrspulse 1.1s ease-in-out infinite; }
.lrs .statusbar.done .dot { background:var(--lrs-green); }
.lrs .statusbar.err  .dot { background:var(--lrs-red); }
.lrs .statusbar .msg { flex:1; min-width:0; }
.lrs .statusbar .jump { color:var(--lrs-accent); cursor:pointer; font-weight:600; white-space:nowrap; }
@keyframes lrspulse { 0%,100%{opacity:.35} 50%{opacity:1} }
.lrs button .bspin { display:inline-block; margin-right:6px; animation:lrsrot .9s linear infinite; }
@keyframes lrsrot { to { transform:rotate(360deg) } }
.lrs .placeholder { color:var(--lrs-muted); font-size:12px; padding:10px 2px; }
.lrs .recent .rrow { display:flex; justify-content:space-between; gap:10px; align-items:center; padding:8px 10px; border:1px solid var(--lrs-border); border-radius:9px; margin:6px 0; cursor:pointer; }
.lrs .recent .rrow:hover { border-color:var(--lrs-accent); }
.lrs .recent .rrow .rmeta { color:var(--lrs-muted); font-family:ui-monospace,Menlo,monospace; font-size:11px; }
.lrs .lanemeta { color:var(--lrs-muted); font-family:ui-monospace,Menlo,monospace; font-size:11px; margin-top:3px; display:flex; gap:10px; flex-wrap:wrap; }
.lrs .laneact { color:var(--lrs-accent); font-size:11.5px; margin-top:3px; }
.lrs .isonote { color:var(--lrs-muted); font-size:11.5px; margin:4px 0 8px; font-style:italic; }
.lrs .decision { border:1px solid var(--lrs-border); border-radius:12px; padding:14px 16px; margin:14px 0; background:var(--lrs-panel); }
.lrs .decision .dsum { font-weight:600; margin:0 0 4px; }
.lrs .decision .dgate.ok { color:var(--lrs-green); }
.lrs .decision .dgate.warn { color:var(--lrs-yellow); font-weight:600; }
.lrs .decision .verdict { font-weight:700; border-radius:6px; padding:2px 9px; font-size:12px; display:inline-block; }
.lrs .decision .verdict.ready { background:var(--lrs-green); color:#04210f; }
.lrs .decision .verdict.blocked { background:var(--lrs-yellow); color:#1c1e21; }
.lrs .decision .cmdbox { display:flex; gap:8px; align-items:flex-start; margin:8px 0; }
.lrs .decision .cmdbox pre { flex:1; margin:0; }
.lrs .decision .cmform { display:grid; grid-template-columns:150px 1fr; gap:8px 10px; align-items:center; margin:10px 0; }
.lrs .decision .cmform .full { grid-column:1 / -1; }
.lrs .decision textarea { width:100%; background:var(--lrs-bg); color:var(--lrs-fg); border:1px solid var(--lrs-border); border-radius:8px; padding:8px 10px; font:inherit; font-size:12.5px; box-sizing:border-box; }
.lrs .decision .preview { background:var(--lrs-bg); border:1px solid var(--lrs-border); border-radius:8px; padding:10px 12px; font:11.5px/1.5 ui-monospace,Menlo,monospace; white-space:pre-wrap; margin:8px 0; }
.lrs .decision .hdrcount { font-size:11px; color:var(--lrs-muted); }
.lrs .decision .hdrcount.over { color:var(--lrs-red); font-weight:700; }
.lrs .decision .committed { color:var(--lrs-green); font-weight:600; }
.lrs .decision .committed code { font-family:ui-monospace,Menlo,monospace; }
`;

// --- persisted UI state (localStorage) --------------------------------------
// Namespaced + versioned so a schema change can be ignored rather than crash on
// an old blob. Only the small, serializable selection state is persisted (never
// the fetched findings/report — those are re-fetched from the job on reopen).
const LS_KEY = "lrs.ui.v1";

function loadUiState() {
  try {
    const raw = window.localStorage.getItem(LS_KEY);
    if (!raw) return {};
    const obj = JSON.parse(raw);
    if (!obj || typeof obj !== "object" || obj.v !== 1) return {};
    return obj.d || {};
  } catch (e) {
    return {};
  }
}

function saveUiState(d) {
  try {
    window.localStorage.setItem(LS_KEY, JSON.stringify({ v: 1, d }));
  } catch (e) {
    /* private mode / quota — persistence is best-effort, never fatal */
  }
}

// A SEPARATE, larger key holds a snapshot of the last COMPLETED review results
// (findings + report html + triage) so that on remount we can re-display the
// last result even when the backend cannot (old backend with no /jobs route, or
// a gateway restart that dropped the in-memory job). Kept apart from LS_KEY so
// the small selection state stays tiny and never fails to save because a big
// result blob blew the quota.
const LS_RESULTS_KEY = "lrs.results.v1";

// ==== PURE-HELPERS-START (no DOM / no react — unit-tested via node) ==========
// These are extracted and exercised by tests/test_report_style_restore.py.

// Build a serialisable snapshot of a finished job's results for the local
// fallback cache. Only what is needed to re-render the results is kept.
function snapshotResults(state) {
  const j = state.job || {};
  return {
    jobId: j.job_id || "",
    repoPath: state.repo ? state.repo.path : "",
    scope: state.scope || "",
    mode: state.mode || "",
    tab: state.tab || "report",
    findings: state.findings || [],
    html: state.html || "",
    accepted: state.accepted || {},
    fileCount: j.file_count || 0,
    diffBytes: j.diff_bytes || 0,
    laneCount: (j.lanes && j.lanes.length) || 0,
    savedAt: Date.now(),
  };
}

// Cap a results snapshot to `maxBytes` of serialised JSON, shedding the heaviest,
// most-reconstructible parts FIRST so the small, load-bearing selection survives:
//   1) drop the rendered report HTML (re-derivable from findings),
//   2) drop finding snippets (the code excerpts, largest per-finding field),
//   3) as a last resort truncate the findings list.
// Returns the (possibly reduced) snapshot; never throws.
function capSnapshot(snap, maxBytes) {
  const cap = maxBytes || 512 * 1024;
  const size = (o) => {
    try { return JSON.stringify(o).length; } catch (e) { return Infinity; }
  };
  let s = snap;
  if (size(s) <= cap) return s;
  // 1) drop the report HTML
  s = { ...s, html: "", _capped: "html" };
  if (size(s) <= cap) return s;
  // 2) strip snippets from findings
  s = { ...s, findings: (s.findings || []).map((f) => {
    const c = { ...f };
    delete c.snippet; delete c.observation_snippet; delete c.code;
    return c;
  }), _capped: "snippets" };
  if (size(s) <= cap) return s;
  // 3) truncate the findings list until it fits (keep at least the count intact)
  const findings = (s.findings || []).slice();
  while (findings.length && size({ ...s, findings }) > cap) findings.pop();
  return { ...s, findings, _capped: "truncated",
    _droppedFindings: (s.findings || []).length - findings.length };
}

// Merge a saved selection blob over defaults for restore. Pure: returns the
// fields to apply. Guards each field's type so a corrupt/old blob cannot crash
// the restore or overwrite a good default with garbage.
function pickRestore(saved) {
  const out = {};
  if (!saved || typeof saved !== "object") return out;
  if (typeof saved.themePref === "string") out.themePref = saved.themePref;
  if (typeof saved.parent === "string") out.parent = saved.parent;
  if (typeof saved.repoPath === "string") out.repoPath = saved.repoPath;
  if (typeof saved.scope === "string") out.scope = saved.scope;
  if (typeof saved.base === "string") out.base = saved.base;
  if (typeof saved.mode === "string") out.mode = saved.mode;
  if (saved.laneSel && typeof saved.laneSel === "object" && !Array.isArray(saved.laneSel)) {
    const ls = {};
    for (const [k, v] of Object.entries(saved.laneSel)) {
      if (Array.isArray(v) && v.every((x) => typeof x === "string")) ls[k] = v;
    }
    out.laneSel = ls;
  }
  if (typeof saved.tab === "string") out.tab = saved.tab;
  if (typeof saved.jobId === "string") out.jobId = saved.jobId;
  if (saved.accepted && typeof saved.accepted === "object") out.accepted = saved.accepted;
  if (Array.isArray(saved.repos)) out.repos = saved.repos;
  if (Array.isArray(saved.surveyEmpty)) out.surveyEmpty = saved.surveyEmpty;
  return out;
}
// ==== PURE-HELPERS-END =======================================================

function loadResultsSnapshot() {
  try {
    const raw = window.localStorage.getItem(LS_RESULTS_KEY);
    if (!raw) return null;
    const obj = JSON.parse(raw);
    if (!obj || typeof obj !== "object" || obj.v !== 1) return null;
    return obj.d || null;
  } catch (e) {
    return null;
  }
}

function saveResultsSnapshot(snap) {
  try {
    const capped = capSnapshot(snap, 512 * 1024);
    window.localStorage.setItem(LS_RESULTS_KEY, JSON.stringify({ v: 1, d: capped }));
  } catch (e) {
    /* best-effort; if even the capped blob will not fit, drop it silently */
    try { window.localStorage.removeItem(LS_RESULTS_KEY); } catch (e2) { /* noop */ }
  }
}

function resolveTheme(pref) {
  if (pref === "dark" || pref === "light") return pref;
  // auto: follow the host, else the OS.
  const host = document.documentElement.getAttribute("data-theme")
    || document.body.getAttribute("data-theme");
  if (host === "dark" || host === "light") return host;
  return (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches)
    ? "light" : "dark";
}

// --- Focus Report styling ---------------------------------------------------
// The vendored sage_lib report is an HTML FRAGMENT (a single <div>) that styles
// itself with CSS variables (--text/--bg/--border/--muted) and expects a themed
// host to define them. Dropped raw into an iframe those variables are undefined,
// so it renders as bare black-on-white serif with invisible borders. We keep the
// fragment byte-for-byte and wrap it in a full document whose <style> (a) defines
// those variables from the resolved app theme, (b) sets the same system sans
// font + background as the app, and (c) turns the flat <details>/rows into padded
// cards with a severity-coloured left border, readable headings and proper pills.
// The theme tokens mirror the app's --lrs-* palette so the report matches the
// surrounding UI in both dark and light.
const REPORT_THEME = {
  dark:  { bg: "#0b0d10", panel: "#14171c", text: "#e6e8eb", muted: "#8b929c",
           border: "#242a31", red: "#FF453A", yellow: "#FF9F0A", green: "#30D158", accent: "#0A84FF" },
  light: { bg: "#ffffff", panel: "#f6f7f9", text: "#1c1e21", muted: "#6b7178",
           border: "#e3e6ea", red: "#FF3B30", yellow: "#FF9500", green: "#34C759", accent: "#0A84FF" },
};

function reportSrcDoc(bodyHtml, theme) {
  const t = REPORT_THEME[theme] || REPORT_THEME.dark;
  const css = `
    :root {
      --bg:${t.bg}; --panel:${t.panel}; --text:${t.text}; --muted:${t.muted};
      --border:${t.border}; --red:${t.red}; --yellow:${t.yellow}; --green:${t.green};
      color-scheme:${theme};
    }
    * { box-sizing:border-box; }
    html,body { margin:0; padding:0; background:${t.bg}; color:${t.text}; }
    body {
      font: 13.5px/1.55 -apple-system,BlinkMacSystemFont,"SF Pro Text","SF Pro Display",
            system-ui,"Segoe UI",Roboto,sans-serif;
      padding: 4px 4px 12px;
    }
    /* headings + summary text readable on the dark panel */
    h1,h2,h3 { color:${t.text}; }
    a { color:${t.accent}; }
    summary { color:${t.text}; }
    summary:hover { color:${t.accent}; }
    /* the report's per-change rows: card look with a severity left border */
    details > div[style*="border-bottom"],
    details > div[style*="padding:16px 0"] {
      background:${t.panel}; border:1px solid ${t.border} !important;
      border-left:3px solid ${t.border} !important; border-radius:10px;
      padding:12px 14px !important; margin:8px 0;
    }
    /* nested finding/design blocks: keep them readable inside the card */
    details div[style*="background:var(--bg)"] { background:${t.bg} !important; }
    /* pills: give them a touch more presence than the tiny defaults */
    span[style*="border-radius:9999px"] {
      font-weight:600 !important; padding:3px 10px !important;
      display:inline-flex; align-items:center; line-height:1.4;
    }
    /* the top summary line and section chevrons */
    details > summary { padding:6px 0 !important; }
    hr { border:0; border-top:1px solid ${t.border}; }
  `;
  return "<!DOCTYPE html><html><head><meta charset='utf-8'>"
    + "<meta name='color-scheme' content='" + theme + "'>"
    + "<style>" + css + "</style></head><body>" + (bodyHtml || "") + "</body></html>";
}

// Imperative DOM builder — unchanged from the original entry, now driven by the
// React wrapper below instead of being the module's entry point. `host` is a
// real DOM element (the wrapper's ref'd <div>); returns a teardown closure.
function mount(host) {
  const container = host;
  container.innerHTML = "";
  const styleTag = el("style"); styleTag.textContent = STYLE;
  container.appendChild(styleTag);

  const root = el("div", { class: "lrs" });
  container.appendChild(root);

  const state = {
    themePref: "auto", parent: "", repos: [], surveyEmpty: [], repo: null,
    scope: "working", record: null, review: null, findings: [],
    report: null, html: "", ndjson: "", autofix: null, tab: "report",
    // base-branch picker: the candidate refs to offer, the chosen base, the
    // auto-detected base (pre-selection), and a note explaining an ambiguity.
    branches: [], base: "", detectedBase: "", baseNote: "", branchesRepo: null,
    // parallel run: the live job (job_id, per-lane status), a poll handle, and
    // whether the collapsed manual-paste fallback is expanded.
    job: null, jobPoll: null, manualOpen: false,
    // per-lane UI toggles: lane id -> bool for "show raw output" and
    // "show prompt"; and a cache of fetched lane prompts (lane id -> text).
    laneRawOpen: {}, lanePromptOpen: {}, lanePrompt: {},
    // review MODE: "aspect" (light per-aspect lanes) or "panel" (cross-model
    // lens panel). Resolved from /panel's default_mode per scope; the panel is
    // offered only for staged + branch. `panel` holds the resolved layout
    // (family->model map + per-lane cost rate) fetched once from GET /panel.
    // laneStepsOpen / droppedOpen drive the panel-only detail toggles.
    mode: "", panel: null, laneStepsOpen: {}, droppedOpen: false,
    // Lens (lane) choice per scope+mode: "<scope>:<mode>" -> [lane ids]. A key
    // with no entry uses the scope's default set from /panel lanes_by_scope.
    laneSel: {},
    // --- findings TRIAGE (per-finding accept/reject + show-code + explain) ---
    // accepted: finding-key -> bool. Seeded on load: red/yellow default ON.
    // Only ACCEPTED findings feed the Focus Report, NDJSON export and fix plan.
    // codeView: key -> {open, loading, data, err}. explain: key ->
    // {open, loading, answer, model, err, history:[{q,a}], follow}.
    accepted: {}, codeView: {}, explain: {},
    // --- UX: status bar + busy flags + recent reviews (this task) ------------
    // status: {kind:"idle|busy|done|err", msg, jump:bool} drives the sticky top
    // bar. busy: action-name -> bool disables + spins the button that owns it.
    // recent: the GET /jobs summary rows (Recent reviews). laneXscriptOpen:
    // lane id -> bool for the per-lane "View transcript" toggle.
    status: { kind: "idle", msg: "", jump: false },
    busy: {}, recent: [], recentOpen: false, laneXscriptOpen: {},
  };

  // decision step (after a run completes): the AI-drafted / user-edited commit
  // message parts, whether the user ticked "Commit anyway" past an open-findings
  // gate, and the recorded commit result. `commit.draft` is the last
  // /commit-message response (carries fallback flag + reviewed diff hash).
  state.commit = {
    draft: null, type: "chore", scope: "", subject: "", body: "",
    breaking: false, anyway: false, committed: null, err: "",
  };

  // --- persisted-state glue --------------------------------------------------
  // Save the small, serializable selection state so leaving and re-entering the
  // page restores where the user was (folder, repo, scope, base, mode, the
  // current job id, and the triage accept/reject choices).
  function persist() {
    saveUiState({
      themePref: state.themePref, parent: state.parent,
      repoPath: state.repo ? state.repo.path : "", scope: state.scope,
      base: state.base, mode: state.mode, tab: state.tab, laneSel: state.laneSel,
      jobId: state.job ? state.job.job_id : "",
      accepted: state.accepted,
      // cache the survey so the repo list re-displays on remount even if a
      // later /survey call fails (folder briefly unreachable / old backend).
      repos: state.repos, surveyEmpty: state.surveyEmpty,
    });
    // When a completed result is on screen, also cache it (capped) so a remount
    // can re-display it if the backend cannot serve /jobs?id= (restart / old
    // backend). Only snapshot terminal results, not an in-flight job.
    if (state.html || (state.findings && state.findings.length)) {
      saveResultsSnapshot(snapshotResults(state));
    }
  }

  // Set the sticky status bar and re-render. kind: idle|busy|done|err.
  function setStatus(kind, msg, jump) {
    state.status = { kind, msg: msg || "", jump: !!jump };
    render();
  }

  // Mark an async action busy/idle by name (drives the button's disabled+spinner).
  function setBusy(name, on) {
    if (on) state.busy[name] = true; else delete state.busy[name];
  }
  function isBusy(name) { return !!state.busy[name]; }

  // A button whose label shows a spinner + busy text while its action runs.
  function busyButton(name, opts) {
    const { label, busyLabel, cls, onclick, ariaLabel } = opts || {};
    const on = isBusy(name);
    const attrs = { type: "button", onclick,
      "aria-busy": String(on), "aria-label": ariaLabel || label };
    if (cls) attrs.class = cls;
    if (on) attrs.disabled = "disabled";
    const kids = [];
    if (on) kids.push(el("span", { class: "bspin" }, "⟳"));
    kids.push(document.createTextNode(on ? (busyLabel || (label + "…")) : label));
    return el("button", attrs, ...kids);
  }

  // Stable key + default-acceptance helpers for a finding. A finding is
  // identified by its file:line:headline (the same triple the backend dedupes
  // on) plus its index, so two findings that differ only by lane still get one
  // row. Default acceptance: red and yellow are accepted by default (they are
  // the two severities this reviewer emits); anything lower defaults to OFF so
  // the user opts IN to low-value noise.
  function findingKey(f, i) {
    return (f.file || "") + ":" + (f.line || 0) + ":" + (f.headline || "") + "#" + i;
  }
  function defaultAccepted(f) {
    return f.severity === "red" || f.severity === "yellow";
  }
  // Seed state.accepted for the current findings, preserving any explicit user
  // choice already made for a key that still exists.
  function seedAccepted() {
    const next = {};
    state.findings.forEach((f, i) => {
      const k = findingKey(f, i);
      next[k] = (k in state.accepted) ? state.accepted[k] : defaultAccepted(f);
    });
    state.accepted = next;
  }
  // The findings the user has ACCEPTED — the input to report / NDJSON / fix plan.
  function acceptedFindings() {
    return state.findings.filter((f, i) => state.accepted[findingKey(f, i)]);
  }

  function applyTheme() { root.setAttribute("data-theme", resolveTheme(state.themePref)); }

  function errBox(e) {
    return el("div", { class: "err" }, "Error: " + (e && e.message ? e.message : String(e)));
  }

  // Build the accessible base-branch <select>. Options come from state.branches
  // (loaded from /branches or a 409 candidates list). The current value is
  // state.base; if empty it falls back to the detected base. When there are no
  // candidates the control explains why and offers a Refresh.
  function baseBranchPicker() {
    const wrap = el("div", { style: "margin-top:10px" });
    wrap.appendChild(el("label", { class: "fld", for: "lrs-base" }, "Base branch to compare against"));
    if (state.branches && state.branches.length) {
      const sel = el("select", { id: "lrs-base", "aria-label": "Base branch to compare against",
        onchange: (ev) => { state.base = ev.target.value; } });
      const chosen = state.base || state.detectedBase || "";
      // A leading "auto-detect" option only when nothing forces an explicit pick.
      if (!state.base && state.detectedBase) {
        // detected base is present and pre-selected below; no auto entry needed.
      }
      for (const b of state.branches) {
        const opt = el("option", { value: b }, b + (b === state.detectedBase ? "  (detected)" : ""));
        if (b === chosen) opt.setAttribute("selected", "selected");
        sel.appendChild(opt);
      }
      // Ensure state.base reflects the pre-selected value so Run sends it even
      // if the user never touches the dropdown.
      if (!state.base) state.base = chosen || (state.branches[0] || "");
      wrap.appendChild(sel);
      wrap.appendChild(el("button", { class: "ghost", style: "margin-left:8px",
        onclick: () => { state.branches = []; state.branchesRepo = null; ensureBranches(true); } },
        "Refresh"));
      if (state.baseNote) wrap.appendChild(el("p", { class: "muted", style: "margin:6px 0 0" }, state.baseNote));
    } else {
      wrap.appendChild(el("p", { class: "muted", style: "margin:4px 0 0" },
        state.baseNote || "Loading branches…"));
      wrap.appendChild(el("button", { class: "ghost", style: "margin-top:6px",
        onclick: () => { state.branchesRepo = null; ensureBranches(true); } }, "Load branches"));
    }
    return wrap;
  }

  // Fetch /branches for the current repo once (cached per repo). ``force``
  // re-fetches. Pre-selects the detected base. Never throws to the UI.
  async function ensureBranches(force) {
    if (!state.repo) return;
    if (!force && state.branchesRepo === state.repo.path && state.branches.length) return;
    try {
      const out = await api("/branches?repo=" + encodeURIComponent(state.repo.path));
      state.branches = out.branches || [];
      state.detectedBase = out.detected_base || "";
      state.branchesRepo = state.repo.path;
      // Pre-select the detected base if the user has not chosen one yet.
      if (!state.base) state.base = state.detectedBase || (state.branches[0] || "");
      if (!state.branches.length) {
        state.baseNote = "This repo has no other branch to compare against.";
      } else if (state.detectedBase) {
        state.baseNote = "Auto-detected base: " + state.detectedBase + " (change if needed).";
      } else {
        state.baseNote = "No base could be auto-detected — pick one to compare against.";
      }
      render();
    } catch (e) {
      state.baseNote = "Could not load branches: " + (e && e.message ? e.message : e);
      render();
    }
  }

  // The scopes for which the cross-model lens panel is offered (all of them —
  // working/staged still DEFAULT to aspect, but the panel is selectable).
  const PANEL_SCOPES = ["working", "staged", "branch"];

  function panelAvailable(scopeId) { return PANEL_SCOPES.includes(scopeId); }

  // The effective review mode for the current scope: an explicit state.mode if
  // set and valid for the scope, else the /panel default for the scope, else
  // aspect.
  function effectiveMode() {
    if (!panelAvailable(state.scope)) return "aspect";
    if (state.mode === "aspect" || state.mode === "panel") return state.mode;
    const dm = (state.panel && state.panel.default_mode) || {};
    return dm[state.scope] === "panel" ? "panel" : "aspect";
  }

  // Lens (lane) choice. Each scope has its own default lane set per mode
  // (/panel lanes_by_scope); the user can tick/untick any lane of the mode's
  // catalog. An empty catalog means an older backend: no lane picker, and the
  // run sends no "lanes" so the backend applies its own default.
  function laneCatalog(mode) {
    return (state.panel && state.panel.catalog && state.panel.catalog[mode]) || [];
  }
  function defaultLaneIds(scopeId, mode) {
    const m = (state.panel && state.panel.lanes_by_scope && state.panel.lanes_by_scope[mode]) || {};
    return Array.isArray(m[scopeId]) ? m[scopeId] : [];
  }
  function laneKey() { return state.scope + ":" + effectiveMode(); }
  function selectedLaneIds() {
    const sel = state.laneSel[laneKey()];
    return Array.isArray(sel) ? sel : defaultLaneIds(state.scope, effectiveMode());
  }
  function toggleLane(id, on) {
    const cur = selectedLaneIds().filter((x) => x !== id);
    if (on) cur.push(id);
    state.laneSel[laneKey()] = cur;
    persist(); render();
  }
  function resetLanes() {
    delete state.laneSel[laneKey()];
    persist(); render();
  }
  const SCOPE_NAMES = { working: "working tree", staged: "unpushed commits", branch: "branch" };

  // Fetch the resolved lens-panel layout (family->model map + per-lane cost
  // rate + default mode per scope) once. Best-effort; never throws to the UI.
  async function ensurePanel(force) {
    if (!force && state.panel) return;
    try {
      state.panel = await api("/panel");
      render();
    } catch (e) {
      // Panel metadata is optional chrome; a failure just leaves aspect mode.
      state.panel = state.panel || { lanes: [], panel_models: {}, default_mode: {} };
    }
  }

  function render() {
    applyTheme();
    root.innerHTML = "";
    // sticky status bar (aria-live) — shows the current activity + a jump link.
    const sb = state.status || { kind: "idle", msg: "" };
    if (sb.msg) {
      const bar = el("div", { class: "statusbar " + (sb.kind || "idle"),
        role: "status", "aria-live": "polite" });
      bar.appendChild(el("span", { class: "dot" }));
      bar.appendChild(el("span", { class: "msg" }, sb.msg));
      if (sb.jump) {
        bar.appendChild(el("span", { class: "jump", role: "button", tabindex: "0",
          onclick: () => { scrollToResults(); },
          onkeydown: (ev) => { if (ev.key === "Enter" || ev.key === " ") scrollToResults(); } },
          "Jump to results ↓"));
      }
      root.appendChild(bar);
    }
    // header + theme switch
    const themeBtns = el("div", { class: "themebtns" });
    for (const t of ["auto", "dark", "light"]) {
      themeBtns.appendChild(el("button", {
        class: "ghost tb" + (state.themePref === t ? " sel" : ""),
        onclick: () => { state.themePref = t; persist(); render(); },
      }, t[0].toUpperCase() + t.slice(1)));
    }
    root.appendChild(el("div", { class: "row" },
      el("div", {},
        el("h1", {}, "Local Review Sage"),
        el("p", { class: "sub" },
          "Review a folder of LOCAL git repos across three scopes — no GitHub, no PR."),
      ),
      themeBtns,
    ));

    // 1) parent folder
    const parentInput = el("input", { type: "text", value: state.parent,
      placeholder: "/absolute/path/to/folder-of-repos" });
    root.appendChild(el("div", { class: "panel" },
      el("label", { class: "fld" }, "1 · Folder of repositories"),
      el("div", { class: "row" },
        parentInput,
        busyButton("survey", { label: "Survey repos", busyLabel: "Surveying repos…",
          onclick: () => loadRepos(parentInput.value.trim()) }),
      ),
      el("p", { class: "muted", style: "margin:6px 0 0;font-size:11.5px" },
        "Scans each repo and shows only the ones that actually have something to "
        + "review — uncommitted changes, unpushed commits, or a branch ahead of its base."),
      // repo-list placeholder / error slot (shown while surveying or on failure).
      isBusy("survey")
        ? el("div", { class: "placeholder", "aria-live": "polite" }, "Surveying repos in this folder…")
        : (state.surveyErr ? el("div", { class: "err" }, "Error: " + state.surveyErr) : null),
    ));

    // 1b) Recent reviews — reopen any past result (persisted across restarts).
    if (state.recent && state.recent.length) {
      const rp = el("div", { class: "panel recent" });
      rp.appendChild(el("div", { class: "row", style: "cursor:pointer",
        onclick: () => { state.recentOpen = !state.recentOpen; render(); } },
        el("label", { class: "fld", style: "margin:0;cursor:pointer" },
          (state.recentOpen ? "▾" : "▸") + " Recent reviews (" + state.recent.length + ")")));
      if (state.recentOpen) {
        for (const r of state.recent) {
          const when = r.finished || r.started;
          const ago = when ? new Date(when * 1000).toLocaleString() : "";
          const statusTxt = r.status === "interrupted" ? "interrupted"
            : (r.status === "done" ? (r.partial ? "done (partial)" : "done") : r.status);
          rp.appendChild(el("div", { class: "rrow", role: "button", tabindex: "0",
            "aria-label": "Reopen review of " + (r.repo || "?") + " " + (r.scope || ""),
            onclick: () => reopenJob(r.job_id),
            onkeydown: (ev) => { if (ev.key === "Enter" || ev.key === " ") reopenJob(r.job_id); } },
            el("div", { style: "min-width:0" },
              el("strong", {}, (r.repo || "?") + " · " + (r.scope || "") + " · " + (r.mode || "")),
              el("div", { class: "rmeta" },
                statusTxt + " · " + r.finding_count + " finding(s)"
                + (r.red ? " · " + r.red + " red" : "") + (r.yellow ? " · " + r.yellow + " yellow" : "")
                + (ago ? "  ·  " + ago : ""))),
            el("div", { class: "rmeta", style: "white-space:nowrap" }, "reopen →")));
        }
      }
      root.appendChild(rp);
    }

    // 2) repos — survey-driven: show only repos with something to review, each
    // annotated with which scopes are available (count + unit). Clicking a repo
    // selects it and preselects its deepest available scope.
    if (state.repos.length) {
      const reviewable = state.repos.filter((r) => r.reviewable);
      const list = el("div", {});
      // Plain, actionable label per scope: verb + what + size. The branch/staged
      // base name comes from the survey record so the label can name it.
      const scopeButtonLabel = (r, sid, sc) => {
        if (sid === "working") {
          return "Review working tree (" + sc.count + " " + sc.unit + ")";
        }
        if (sid === "staged") {
          const base = sc.base ? (" vs " + sc.base) : "";
          return "Review unpushed commits" + base + " (" + sc.count + " " + sc.unit + ")";
        }
        // branch
        if (sc.ambiguous_base) return "Review branch (pick a base)";
        const base = sc.base ? (" vs " + sc.base) : "";
        return "Review branch" + base + " (" + sc.count + " " + sc.unit + ")";
      };
      for (const r of reviewable) {
        const scopeObj = r.scopes || {};
        const availIds = ["working", "staged", "branch"].filter(
          (sid) => (scopeObj[sid] || {}).available);
        // Clear count of how many of the three scopes are available.
        const nAvail = availIds.length;
        const countLine = el("div", { class: "scopecount" },
          nAvail + (nAvail === 1 ? " scope available" : " scopes available"));
        // One real, keyboard-accessible <button> per available scope. Clicking
        // it selects the repo + scope and starts the review immediately (or, for
        // an ambiguous branch base, opens the base picker). Marked "scope-start".
        const starts = el("div", { class: "scope-starts" });
        for (const sid of availIds) {
          const sc = scopeObj[sid];
          const label = scopeButtonLabel(r, sid, sc);
          const bkey = "start:" + r.path + ":" + sid;
          const on = isBusy(bkey);
          const battrs = {
            type: "button",
            class: "scope-start",
            "aria-label": label + " — " + r.name,
            "aria-busy": String(on),
            title: label,
            onclick: (ev) => { ev.stopPropagation(); startScopeReview(r, sid); },
          };
          if (on) battrs.disabled = "disabled";
          const bkids = [];
          if (on) bkids.push(el("span", { class: "bspin" }, "⟳"));
          bkids.push(document.createTextNode(on ? "Starting…" : label));
          starts.appendChild(el("button", battrs, ...bkids));
        }
        list.appendChild(el("div", {
          class: "repo" + (state.repo && state.repo.path === r.path ? " sel" : ""),
          onclick: () => {
            if (!state.repo || state.repo.path !== r.path) {
              state.branches = []; state.base = ""; state.detectedBase = "";
              state.baseNote = ""; state.branchesRepo = null;
            }
            state.repo = r;
            // Preselect the deepest available scope for this repo.
            if (r.recommended) state.scope = r.recommended;
            if (state.scope === "branch" || state.scope === "staged") ensureBranches();
            persist();
            render();
          },
        },
          el("div", { style: "flex:1;min-width:0" }, el("strong", {}, r.name),
            el("div", { class: "b" }, r.path),
            countLine,
            starts),
          el("div", { class: "b", style: "white-space:nowrap;margin-left:12px" },
            r.branch ? ("⎇ " + r.branch) : "detached"),
        ));
      }
      const panelKids = [
        el("label", { class: "fld" },
          "2 · Pick a repository (" + reviewable.length + " with changes)"),
      ];
      if (reviewable.length) {
        panelKids.push(list);
      } else {
        panelKids.push(el("p", { class: "muted", style: "margin:4px 0 0" },
          "No repo in this folder has anything to review right now — every working "
          + "tree is clean and no branch is ahead of its base."));
      }
      // Muted footer listing repos with nothing to review, for transparency.
      const empties = state.surveyEmpty || [];
      if (empties.length) {
        panelKids.push(el("p", { class: "muted", style: "margin:8px 0 0;font-size:11px" },
          "Nothing to review (" + empties.length + "): " + empties.join(", ")));
      }
      root.appendChild(el("div", { class: "panel" }, ...panelKids));
    }

    // 3) scope + run — scopes without content for THIS repo are shown disabled.
    if (state.repo) {
      const repoScopes = state.repo.scopes || {};
      const scopeWrap = el("div", {});
      for (const s of SCOPES) {
        const sc = repoScopes[s.id] || {};
        // A scope is offered when the survey says it is available. If the survey
        // is absent (e.g. legacy repo record), fall back to enabled.
        const known = repoScopes[s.id] !== undefined;
        const avail = known ? !!sc.available : true;
        const cntNote = (known && sc.available)
          ? (sc.ambiguous_base ? " — choose a base" : "  (" + sc.count + " " + sc.unit + ")")
          : "";
        const disabledNote = (known && !sc.available && sc.reason) ? (" — " + sc.reason) : "";
        scopeWrap.appendChild(el("div", {
          class: "scope" + (state.scope === s.id ? " sel" : "") + (avail ? "" : " off"),
          style: avail ? "" : "opacity:0.5;cursor:not-allowed",
          onclick: () => {
            if (!avail) return;
            state.scope = s.id;
            if (s.id === "branch" || s.id === "staged") ensureBranches();
            persist();
            render();
          },
        },
          el("div", { class: "h" }, s.label + cntNote),
          el("div", { class: "hint" }, s.hint + disabledNote),
        ));
      }

      // Base-branch picker — shown for the branch scope (and staged, which also
      // resolves a base when there is no upstream). Filled from /branches, or
      // from the 409 ambiguous_base candidates. Pre-selects the detected base.
      const scopePanelKids = [
        el("label", { class: "fld" }, "3 · Scope"),
        scopeWrap,
      ];
      if (state.scope === "branch" || state.scope === "staged") {
        scopePanelKids.push(baseBranchPicker());
      }
      // Mode selector — only for scopes that offer the lens panel.
      if (panelAvailable(state.scope)) {
        ensurePanel();
        const em = effectiveMode();
        const modeRow = el("div", { style: "margin-top:12px" });
        modeRow.appendChild(el("label", { class: "fld" }, "Review mode"));
        const pills = el("div", { class: "tabs", style: "margin:0 0 6px" });
        for (const [id, lbl] of [["aspect", "Aspect lanes"], ["panel", "Lens panel"]]) {
          pills.appendChild(el("div", {
            class: "tab" + (em === id ? " sel" : ""),
            onclick: () => { state.mode = id; persist(); render(); },
          }, lbl));
        }
        modeRow.appendChild(pills);
        if (em === "panel") {
          modeRow.appendChild(el("p", { class: "muted", style: "margin:2px 0 0;font-size:11.5px" },
            "Cross-model lens panel — KiroCrew CI review lenses as lanes, per-family model, "
            + "find-then-disprove validation, BLOCK/CONCERNS/PASS verdicts."));
          if (state.panel && state.panel.panel_models) {
            const mm = state.panel.panel_models || {};
            modeRow.appendChild(el("p", { class: "muted", style: "margin:4px 0 0;font-size:11.5px" },
              "Models — Claude lanes: " + (mm.claude || "?") + " · GPT lanes: " + (mm.gpt || "?")
              + ". Edit data/config.json \"panel_models\" to change."));
          }
        } else {
          modeRow.appendChild(el("p", { class: "muted", style: "margin:2px 0 0;font-size:11.5px" },
            "Aspect lanes — the light per-aspect reviewer lanes, on the default model."));
        }
        modeRow.appendChild(lanePicker(em));
        scopePanelKids.push(modeRow);
      }
      scopePanelKids.push(
        el("div", { class: "row", style: "margin-top:10px" },
          busyButton("run", { label: "Run review", busyLabel: "Starting…", onclick: runReview }),
          busyButton("scope", { label: "Build diff record only", busyLabel: "Building diff…",
            cls: "ghost", onclick: runScope }),
          state.record
            ? el("span", { class: "muted" },
                (state.record.files ? state.record.files.length : 0) + " file(s) · "
                + (state.record.diff_bytes || 0) + " diff bytes · base "
                + (state.record.base || "—"))
            : null,
        ),
        el("p", { class: "muted", style: "margin:8px 0 0;font-size:11.5px" },
          effectiveMode() === "panel"
            ? "Lens panel fans out one lens lane per model family in parallel; the "
              + "find-then-disprove chains run their validate step after discovery, "
              + "then everything merges with a panel verdict."
            : "Run review fans out one reviewer session per aspect lane in parallel, "
              + "then merges the findings automatically."),
      );
      root.appendChild(el("div", { class: "panel" }, ...scopePanelKids));
    }

    // 4) live lane list (parallel run) — the primary results path
    if (state.job) {
      const j = state.job;
      const isPanel = (j.mode === "panel");
      const lanePanel = el("div", { class: "panel", id: "lrs-lanes" });
      lanePanel.appendChild(el("label", { class: "fld" },
        "4 · " + (isPanel ? "Lens panel" : "Review") + " lanes (" + (j.scope || state.scope) + ")"));
      // Which MODE actually ran + the lane/lens names — so "whatever lens I
      // choose it does the same review" is answerable at a glance.
      const laneNames = (j.lanes || []).map((l) => l.label).filter(Boolean).join(", ");
      lanePanel.appendChild(el("p", { class: "muted", style: "margin:0 0 4px;font-size:11.5px" },
        "Mode: " + (isPanel ? "Lens panel" : "Aspect lanes")
        + (laneNames ? " · lanes: " + laneNames : "")));
      // Changing the mode in step 3 does NOT re-run: this list is still the last
      // run. Say so, so the user knows to press Run review.
      const jobLaneIds = (j.lanes || []).map((l) => l.id).sort().join(",");
      const pickedLaneIds = laneCatalog(effectiveMode()).length
        ? selectedLaneIds().slice().sort().join(",") : jobLaneIds;
      if ((j.scope || state.scope) === state.scope && effectiveMode() === j.mode
          && pickedLaneIds !== jobLaneIds) {
        lanePanel.appendChild(el("p", { class: "err", style: "margin:0 0 8px;font-size:11.5px" },
          "You changed the lenses in step 3. The lanes below are from the previous run. "
          + "Press Run review to start a new run with your lenses."));
      }
      if (panelAvailable(state.scope) && (j.scope || state.scope) === state.scope
          && effectiveMode() !== j.mode) {
        lanePanel.appendChild(el("p", { class: "err", style: "margin:0 0 8px;font-size:11.5px" },
          "You selected " + (effectiveMode() === "panel" ? "Lens panel" : "Aspect lanes")
          + " in step 3. The lanes below are from the previous run ("
          + (isPanel ? "Lens panel" : "Aspect lanes") + "). Press Run review to start a new run."));
      }
      // If the mode that ran differs from what was explicitly requested, say so.
      if (j.requested_mode && j.requested_mode !== j.mode) {
        lanePanel.appendChild(el("p", { class: "err", style: "margin:0 0 8px;font-size:11.5px" },
          "Note: you requested the " + (j.requested_mode === "panel" ? "lens panel" : "aspect lanes")
          + " but this scope ran " + (isPanel ? "the lens panel" : "aspect lanes") + " instead."));
      }
      // Make the one-agent-one-context misconception explicit.
      lanePanel.appendChild(el("p", { class: "isonote" },
        "Each lane runs in its own isolated reviewer session — separate context, "
        + "separate model turn. They do not share state."));
      // Panel verdict banner (once terminal).
      if (isPanel && j.all_terminal && j.panel_verdict) {
        const vcolor = { BLOCK: "var(--lrs-red)", CONCERNS: "var(--lrs-yellow)",
          PASS: "var(--lrs-green)" }[j.panel_verdict] || "var(--lrs-muted)";
        lanePanel.appendChild(el("div", { style: "margin:0 0 8px;font-weight:700;color:" + vcolor },
          "Panel verdict: " + j.panel_verdict));
      }
      // Diff size reviewed — so the user can see the target was NOT empty even
      // when the merged findings are zero.
      lanePanel.appendChild(el("p", { class: "muted", style: "margin:0 0 8px;font-size:11.5px" },
        "Reviewing " + (j.file_count || 0) + " file(s) · " + (j.diff_bytes || 0)
        + " diff bytes · base " + (j.base || "—")));
      const statusLine = j.error
        ? el("div", { class: "err" }, "Run error: " + j.error)
        : el("p", { class: "muted", style: "margin:0 0 8px" },
            j.status === "done"
              ? ("All lanes finished" + (j.partial ? " (some lanes failed or returned unparseable output — see below)" : "")
                 + " · merged findings ready below.")
              : "Reviewing… lanes run in parallel and merge automatically.");
      lanePanel.appendChild(statusLine);
      const laneList = el("div", {});
      for (const lane of (j.lanes || [])) {
        const badge = {
          queued: "•", running: "⟳", done: "✓", failed: "✕", unparsed: "⚠",
          skipped: "–",
        }[lane.status] || "•";
        const color = {
          done: "var(--lrs-green)", failed: "var(--lrs-red)",
          unparsed: "var(--lrs-yellow)", skipped: "var(--lrs-muted)",
          running: "var(--lrs-accent)", queued: "var(--lrs-muted)",
        }[lane.status] || "var(--lrs-muted)";
        // Status detail: findings count for done, a clear label for unparsed.
        const detail = lane.status === "done"
          ? (" · " + (lane.findings || 0) + " finding(s)"
             + (lane.dropped ? " · " + lane.dropped + " dropped" : ""))
          : lane.status === "unparsed"
            ? " · no parseable result"
            : "";
        const laneRow = el("div", { style: "border:1px solid var(--lrs-border);border-radius:9px;margin:6px 0;padding:8px 12px" });
        // Panel lanes show a model + family chip and a verdict chip.
        const chips = [];
        if (isPanel && lane.model) {
          const rate = (lane.rate == null) ? "" : (" " + lane.rate + "×");
          chips.push(el("span", { class: "b", style: "margin-left:8px" },
            "[" + lane.model + rate + "]"));
        }
        if (isPanel && lane.verdict) {
          const vc = { BLOCK: "var(--lrs-red)", CONCERNS: "var(--lrs-yellow)",
            PASS: "var(--lrs-green)" }[lane.verdict] || "var(--lrs-muted)";
          chips.push(el("span", { class: "b", style: "margin-left:8px;color:" + vc }, lane.verdict));
        }
        laneRow.appendChild(el("div", { class: "row", style: "justify-content:space-between" },
          el("div", {},
            el("strong", { style: "color:" + color }, badge + "  " + lane.label),
            ...chips,
            lane.error ? el("div", { class: "b", style: "color:var(--lrs-red);white-space:pre-wrap" }, lane.error) : null),
          el("div", { class: "b" }, lane.status + detail)));
        // Per-lane visibility: session id, model, elapsed — proof each lane is a
        // distinct isolated reviewer session, not one shared context.
        const metaBits = [];
        if (lane.session_id) metaBits.push("session " + String(lane.session_id).slice(0, 12));
        if (lane.model) metaBits.push("model " + lane.model);
        if (lane.elapsed != null) metaBits.push(lane.elapsed + "s");
        if (metaBits.length) {
          const meta = el("div", { class: "lanemeta" });
          metaBits.forEach((m) => meta.appendChild(el("span", {}, m)));
          laneRow.appendChild(meta);
        }
        // Live activity line while the lane runs (from the on_activity hook).
        if (lane.status === "running" && lane.activity) {
          laneRow.appendChild(el("div", { class: "laneact", "aria-live": "polite" },
            "⟳ " + lane.activity));
        }
        // Panel: a per-lane "steps" toggle showing the chain's per-step state.
        if (isPanel && lane.steps && lane.steps.length > 1) {
          const stepsBtn = el("button", { class: "ghost tb", style: "font-size:11px;padding:3px 8px;margin-top:6px",
            onclick: () => { state.laneStepsOpen[lane.id] = !state.laneStepsOpen[lane.id]; render(); } },
            (state.laneStepsOpen[lane.id] ? "▾" : "▸") + " Steps (" + lane.steps.length + ")");
          laneRow.appendChild(stepsBtn);
          if (state.laneStepsOpen[lane.id]) {
            const stepsBox = el("div", { style: "margin-top:6px" });
            for (const s of lane.steps) {
              const sc = { done: "var(--lrs-green)", failed: "var(--lrs-red)",
                unparsed: "var(--lrs-yellow)", skipped: "var(--lrs-muted)",
                running: "var(--lrs-accent)", queued: "var(--lrs-muted)" }[s.status] || "var(--lrs-muted)";
              stepsBox.appendChild(el("div", { class: "b", style: "margin:2px 0;color:" + sc },
                "· " + s.label + " — " + s.status
                + (s.verdict ? " (" + s.verdict + ")" : "")
                + (s.findings ? " · " + s.findings + " finding(s)" : "")
                + (s.dropped ? " · " + s.dropped + " dropped" : "")
                + (s.error ? " — " + s.error.split("\n")[0] : "")));
            }
            laneRow.appendChild(stepsBox);
          }
        }
        // Toggle row: raw output (when present) + prompt.
        const toggles = el("div", { class: "row", style: "margin-top:6px;gap:6px" });
        if (lane.raw) {
          toggles.appendChild(el("button", { class: "ghost tb", style: "font-size:11px;padding:3px 8px",
            onclick: () => { state.laneRawOpen[lane.id] = !state.laneRawOpen[lane.id]; render(); } },
            (state.laneRawOpen[lane.id] ? "▾" : "▸") + " Show raw output"));
        }
        toggles.appendChild(el("button", { class: "ghost tb", style: "font-size:11px;padding:3px 8px",
          onclick: () => { toggleLanePrompt(lane.id); } },
          (state.lanePromptOpen[lane.id] ? "▾" : "▸") + " Show prompt"));
        if (lane.raw) {
          toggles.appendChild(el("button", { class: "ghost tb", style: "font-size:11px;padding:3px 8px",
            "aria-expanded": String(!!state.laneXscriptOpen[lane.id]),
            onclick: () => { state.laneXscriptOpen[lane.id] = !state.laneXscriptOpen[lane.id]; render(); } },
            (state.laneXscriptOpen[lane.id] ? "▾" : "▸") + " View transcript"));
        }
        laneRow.appendChild(toggles);
        if (lane.raw && state.laneRawOpen[lane.id]) {
          laneRow.appendChild(el("pre", { style: "margin-top:6px;max-height:320px" }, lane.raw));
        }
        if (lane.raw && state.laneXscriptOpen[lane.id]) {
          laneRow.appendChild(el("div", { class: "lanemeta", style: "margin-top:6px" },
            "Full reply from this lane's isolated reviewer session"
            + (lane.session_id ? " (" + String(lane.session_id).slice(0, 12) + ")" : "")));
          laneRow.appendChild(el("pre", { style: "margin-top:4px;max-height:420px" }, lane.raw));
        }
        if (state.lanePromptOpen[lane.id]) {
          laneRow.appendChild(el("pre", { style: "margin-top:6px;max-height:320px" },
            state.lanePrompt[lane.id] || "Loading prompt…"));
        }
        laneList.appendChild(laneRow);
      }
      lanePanel.appendChild(laneList);
      // Panel: "Dropped by validation" collapsed section — candidates a
      // validate/falsify step killed, preserved so nothing is silently lost.
      if (isPanel && j.all_terminal && Array.isArray(j.dropped) && j.dropped.length) {
        const dropBtn = el("div", { class: "row", style: "cursor:pointer;margin-top:8px",
          onclick: () => { state.droppedOpen = !state.droppedOpen; render(); } },
          el("label", { class: "fld", style: "margin:0;cursor:pointer" },
            (state.droppedOpen ? "▾" : "▸") + " Dropped by validation (" + j.dropped.length + ")"));
        lanePanel.appendChild(dropBtn);
        if (state.droppedOpen) {
          const box = el("div", { style: "margin-top:6px" });
          for (const d of j.dropped) {
            box.appendChild(el("div", { class: "b", style: "margin:3px 0" },
              "· [" + (d.lane || "?") + "] " + (d.headline || "(no headline)")
              + " — " + (d.reason || "dropped")));
          }
          lanePanel.appendChild(box);
        }
      }
      root.appendChild(lanePanel);
    }

    // 4b) manual fallback — the original hand-to-agent / paste-back path, kept
    // collapsed. Only meaningful once a diff record has been built (state.review).
    if (state.review) {
      const manualPanel = el("div", { class: "panel" });
      manualPanel.appendChild(el("div", { class: "row", style: "cursor:pointer",
        onclick: () => { state.manualOpen = !state.manualOpen; render(); } },
        el("label", { class: "fld", style: "margin:0;cursor:pointer" },
          (state.manualOpen ? "▾" : "▸") + " Manual fallback — hand the task to an agent, paste findings back")));
      if (state.manualOpen) {
        manualPanel.appendChild(el("p", { class: "muted", style: "margin:8px 0 8px" },
          "Use this if the reviewer runtime is unavailable: paste the task into "
          + "the local-review skill / an agent, then paste its findings JSON back."));
        manualPanel.appendChild(el("pre", {}, state.review.review_task || ""));
        manualPanel.appendChild(el("div", { class: "row" },
          el("textarea", { id: "lrs-findings", rows: "5",
            style: "width:100%;background:var(--lrs-bg);color:var(--lrs-fg);border:1px solid var(--lrs-border);border-radius:8px;padding:10px;font:11.5px ui-monospace,Menlo,monospace",
            placeholder: "{\"findings\":[ ... ]}  — the reviewing agent JSON output" }),
        ));
        manualPanel.appendChild(el("div", { class: "row", style: "margin-top:8px" },
          el("button", { onclick: ingestFindings }, "Load findings"),
          state.findings.length
            ? el("span", { class: "muted" }, state.findings.length + " finding(s) loaded")
            : null,
        ));
      }
      root.appendChild(manualPanel);
    }

    // 5) findings triage — one row per merged finding: accept/reject, show
    // code, explain. The accepted set drives the report / NDJSON / fix plan.
    if (state.findings.length) {
      seedAccepted();
      root.appendChild(findingsPanel());
    }

    // results tabs
    if (state.findings.length || state.report) {
      const tabs = el("div", { class: "tabs" });
      for (const [id, lbl] of [["report", "Focus Report"], ["ndjson", "NDJSON export"], ["fix", "Coordinated fix plan"]]) {
        tabs.appendChild(el("div", {
          class: "tab" + (state.tab === id ? " sel" : ""),
          onclick: () => { state.tab = id; persist(); showTab(); },
        }, lbl));
      }
      root.appendChild(tabs);
      root.appendChild(el("div", { id: "lrs-tabbody" }));
      showTab();
    }

    // 6) decision step — shown once the run is complete (even with 0 findings,
    // where the results tabs above do not render). Working-tree scope offers an
    // AI-assisted commit; other scopes show a verdict + copyable git command.
    if (runComplete()) {
      root.appendChild(decisionPanel());
    }
  }

  // --- findings triage panel + helpers ---------------------------------------

  // The whole triage panel: a select-all/none control, an "N of M accepted"
  // count, and one row per finding with accept/reject, Show code, Explain.
  function findingsPanel() {
    const panel = el("div", { class: "panel" });
    const total = state.findings.length;
    const accepted = acceptedFindings().length;
    panel.appendChild(el("label", { class: "fld" },
      "5 · Triage findings — accept the ones to act on"));
    panel.appendChild(el("p", { class: "muted", style: "margin:0 0 8px;font-size:11.5px" },
      "Only ACCEPTED findings feed the Focus Report, NDJSON export and the "
      + "coordinated fix plan. Rejected findings stay visible, dimmed. "
      + "Red and yellow are accepted by default."));

    // select-all / none + live count
    const ctl = el("div", { class: "acceptctl" });
    ctl.appendChild(el("button", { class: "mini", type: "button",
      "aria-label": "Accept all findings",
      onclick: () => { state.findings.forEach((f, i) => { state.accepted[findingKey(f, i)] = true; }); afterAcceptChange(); } },
      "Select all"));
    ctl.appendChild(el("button", { class: "mini", type: "button",
      "aria-label": "Reject all findings",
      onclick: () => { state.findings.forEach((f, i) => { state.accepted[findingKey(f, i)] = false; }); afterAcceptChange(); } },
      "Select none"));
    ctl.appendChild(el("span", { class: "count", "aria-live": "polite" },
      accepted + " of " + total + " accepted"));
    panel.appendChild(ctl);

    state.findings.forEach((f, i) => {
      panel.appendChild(findingRow(f, i));
    });
    return panel;
  }

  function findingRow(f, i) {
    const key = findingKey(f, i);
    const isAccepted = !!state.accepted[key];
    const sev = f.severity === "red" ? "red" : "yellow";
    const row = el("div", { class: "finding" + (isAccepted ? "" : " rejected") });

    // header: accept checkbox + severity + headline
    const cbId = "acc-" + i;
    const cb = el("input", { type: "checkbox", id: cbId,
      "aria-label": "Accept finding: " + (f.headline || "finding " + (i + 1)) });
    if (isAccepted) cb.setAttribute("checked", "checked");
    cb.addEventListener("change", (ev) => {
      state.accepted[key] = ev.target.checked; afterAcceptChange();
    });
    const head = el("div", { class: "fhead" },
      el("label", { class: "acc", for: cbId }, cb),
      el("span", { class: "sev " + sev }, sev),
      el("div", { style: "flex:1;min-width:0" },
        el("strong", {}, f.headline || "(no headline)"),
        el("div", { class: "fmeta" },
          (f.file || "(unknown file)") + (f.line ? ":" + f.line : "")
          + (f.dimension ? "  ·  " + String(f.dimension).split("(")[0].trim() : "")
          + (f.lanes && f.lanes.length ? "  ·  lanes: " + f.lanes.join(", ") : "")),
      ),
    );
    row.appendChild(head);

    // body: observation / consequence / suggestion (whichever are present)
    const bodyBits = [];
    if (f.observation) bodyBits.push(el("div", { class: "fbody" }, f.observation));
    if (f.consequence) bodyBits.push(el("div", { class: "fbody muted" }, "Why it matters: " + f.consequence));
    if (f.suggestion) bodyBits.push(el("div", { class: "fbody" }, "Suggested fix: " + f.suggestion));
    bodyBits.forEach((b) => row.appendChild(b));

    // actions: Show code + Explain
    const cv = state.codeView[key] || {};
    const ex = state.explain[key] || {};
    const actions = el("div", { class: "factions" });
    actions.appendChild(el("button", { class: "mini", type: "button",
      "aria-expanded": String(!!cv.open),
      "aria-label": (cv.open ? "Hide" : "Show") + " code for " + (f.headline || "finding"),
      onclick: () => toggleCode(key, f) },
      (cv.open ? "▾ " : "▸ ") + "Show code"));
    actions.appendChild(el("button", { class: "mini", type: "button",
      "aria-expanded": String(!!ex.open),
      "aria-label": (ex.open ? "Hide" : "Show") + " explanation for " + (f.headline || "finding"),
      onclick: () => toggleExplain(key, f) },
      (ex.open ? "▾ " : "▸ ") + "Explain"));
    row.appendChild(actions);

    // inline code viewer
    if (cv.open) row.appendChild(codeViewer(key, f));
    // inline explanation
    if (ex.open) row.appendChild(explainViewer(key, f));
    return row;
  }

  // Accepting/rejecting invalidates any built report/ndjson/fixplan (they were
  // built from the previous accepted set), so clear them and re-render.
  function afterAcceptChange() {
    state.report = null; state.html = ""; state.ndjson = ""; state.autofix = null;
    // Persist triage choices: to the job on disk (survives restart) and locally.
    if (state.job && state.job.job_id) {
      api("/jobs", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ id: state.job.job_id, triage: state.accepted }) }).catch(() => {});
    }
    persist();
    render();
  }

  // --- decision step (after a review completes) ------------------------------

  // A run is COMPLETE (decision-ready) when the current job is terminal. The
  // snapshot-fallback stand-in also sets all_terminal, so a restored result is
  // decision-ready too. An in-flight or absent job is not.
  function runComplete() {
    const j = state.job;
    return !!(j && j.all_terminal
      && (j.status === "done" || j.status === "interrupted"));
  }

  // Count ACCEPTED red (critical) / yellow (major) findings — the two that gate
  // a commit — plus the accepted/rejected totals for the summary line.
  function severityCounts() {
    let critOpen = 0, majorOpen = 0, accepted = 0, rejected = 0;
    state.findings.forEach((f, i) => {
      const on = !!state.accepted[findingKey(f, i)];
      if (on) {
        accepted += 1;
        if (f.severity === "red") critOpen += 1;
        else if (f.severity === "yellow") majorOpen += 1;
      } else {
        rejected += 1;
      }
    });
    return { critOpen, majorOpen, accepted, rejected,
      total: state.findings.length };
  }

  // The commit gate. `blocked` is true when accepted critical/major findings
  // remain AND the user has not ticked "Commit anyway". `enabled` is whether the
  // Commit button may fire.
  function decisionGate() {
    const c = severityCounts();
    const openBlocking = c.critOpen + c.majorOpen;
    const blocked = openBlocking > 0 && !state.commit.anyway;
    return { ...c, openBlocking, blocked, enabled: !blocked };
  }

  // The final commit message text from the current draft parts (header + body).
  function commitMessageText() {
    const cm = state.commit;
    const t = (cm.type || "").trim();
    const s = (cm.scope || "").trim();
    const subj = (cm.subject || "").trim().replace(/\.+$/, "").trim();
    const bang = cm.breaking ? "!" : "";
    const scopePart = s ? "(" + s + ")" : "";
    const header = t + scopePart + bang + ": " + subj;
    const body = (cm.body || "").trim();
    return { header, full: body ? header + "\n\n" + body : header };
  }

  // The git command a user would run themselves for a staged/branch scope
  // (we never push). For staged: nothing to commit at this scope — the changes
  // are already committed; offer the push command as reference only. For branch
  // the same. We show a plain, copyable command; the app does NOT run it.
  function manualGitCommand() {
    if (state.scope === "staged") {
      // unpushed commits already exist; the user pushes them themselves.
      return "git push";
    }
    if (state.scope === "branch") {
      const b = (state.job && state.job.base) || state.base || "<base>";
      return "git push -u origin HEAD   # branch reviewed vs " + b;
    }
    return "";
  }

  // Build the decision panel shown under the results once a run is complete.
  function decisionPanel() {
    const panel = el("div", { class: "decision", id: "lrs-decision" });
    panel.appendChild(el("label", { class: "fld" }, "6 · Decision"));

    const g = decisionGate();
    // Summary line.
    const sum = (g.total === 0)
      ? "0 findings"
      : (g.total + " findings: " + g.critOpen + " critical/" + g.majorOpen
         + " major open, " + g.accepted + " accepted, " + g.rejected + " rejected");
    panel.appendChild(el("p", { class: "dsum" }, sum));

    // Already committed? Show it and stop (a second commit needs a fresh review).
    if (state.commit.committed) {
      const c = state.commit.committed;
      panel.appendChild(el("p", { class: "committed" },
        "✓ Committed ", el("code", {}, (c.sha || "").slice(0, 12)), " ", (c.header || "")));
      return panel;
    }

    // Working-tree scope: offer a Commit action. Other scopes: verdict + command.
    if (state.scope === "working") {
      decisionWorking(panel, g);
    } else {
      decisionOtherScope(panel, g);
    }
    if (state.commit.err) {
      panel.appendChild(el("div", { class: "err", style: "margin:8px 0 0" }, state.commit.err));
    }
    return panel;
  }

  // Staged / branch: no automatic push. A plain verdict + the copyable command.
  function decisionOtherScope(panel, g) {
    const ready = g.openBlocking === 0;
    panel.appendChild(el("p", {},
      el("span", { class: "verdict " + (ready ? "ready" : "blocked") },
        ready ? "Ready" : "Fix accepted findings first")));
    panel.appendChild(el("p", { class: "muted", style: "font-size:11.5px;margin:6px 0" },
      "This scope reviews committed work — Local Review Sage never pushes. "
      + "Run this yourself when ready:"));
    const cmd = manualGitCommand();
    const box = el("div", { class: "cmdbox" });
    box.appendChild(el("pre", {}, cmd));
    box.appendChild(el("button", { class: "mini", type: "button",
      onclick: (ev) => { copyText(cmd); flashCopied(ev.target); } }, "Copy"));
    panel.appendChild(box);
  }

  // Working scope: the AI-assisted commit flow.
  function decisionWorking(panel, g) {
    if (g.blocked) {
      panel.appendChild(el("p", { class: "dgate warn" },
        "⚠ " + g.openBlocking + " accepted critical/major finding(s) still open. "
        + "Fix them, or commit anyway."));
      const row = el("div", { class: "row", style: "margin:6px 0" });
      const cbId = "commit-anyway";
      const cb = el("input", { type: "checkbox", id: cbId,
        "aria-label": "Commit anyway despite open findings" });
      cb.addEventListener("change", (ev) => {
        state.commit.anyway = ev.target.checked; render();
      });
      row.appendChild(el("label", { class: "acc", for: cbId }, cb, "Commit anyway"));
      row.appendChild(el("button", { class: "mini", type: "button",
        onclick: () => { state.tab = "fix"; scrollToResults(); render(); } },
        "Build fix plan first"));
      panel.appendChild(row);
    }

    // Draft / regenerate the message.
    const draftRow = el("div", { class: "row", style: "margin:8px 0" });
    draftRow.appendChild(busyButton("commitmsg", {
      label: state.commit.draft ? "Regenerate message" : "Draft commit message",
      busyLabel: "Drafting…", cls: "ghost", onclick: draftCommitMessage }));
    if (state.commit.draft && state.commit.draft.fallback) {
      draftRow.appendChild(el("span", { class: "muted", style: "font-size:11.5px" },
        "AI reply unusable — deterministic fallback shown; edit it below."));
    }
    panel.appendChild(draftRow);

    // The editable form (always present so the user can write a message by hand
    // even before drafting).
    panel.appendChild(commitForm());

    // Live preview + header counter.
    const { header, full } = commitMessageText();
    const over = header.length > 72;
    panel.appendChild(el("p", { class: "hdrcount" + (over ? " over" : "") },
      "Header: " + header.length + "/72 chars"));
    panel.appendChild(el("div", { class: "preview" }, full));

    // Commit button — disabled by the gate or an empty/over-long header.
    const subjOk = !!(state.commit.subject || "").trim();
    const canCommit = g.enabled && subjOk && !over;
    const btn = busyButton("commit", {
      label: g.blocked ? "Commit anyway" : "Commit these changes",
      busyLabel: "Committing…", onclick: doCommit });
    if (!canCommit) btn.setAttribute("disabled", "disabled");
    panel.appendChild(btn);
  }

  // The editable commit-message form (type dropdown, scope, subject, body,
  // breaking checkbox). Each field writes state.commit and re-renders.
  function commitForm() {
    const cm = state.commit;
    const form = el("div", { class: "cmform" });
    // type dropdown
    form.appendChild(el("label", { class: "fld", style: "margin:0" }, "Type"));
    const sel = el("select");
    COMMIT_TYPES.forEach((t) => {
      const o = el("option", { value: t }, t);
      if (t === cm.type) o.setAttribute("selected", "selected");
      sel.appendChild(o);
    });
    sel.addEventListener("change", (ev) => { state.commit.type = ev.target.value; render(); });
    form.appendChild(sel);
    // scope
    form.appendChild(el("label", { class: "fld", style: "margin:0" }, "Scope (optional)"));
    const scin = el("input", { type: "text", value: cm.scope || "",
      placeholder: "e.g. api, ui, backend" });
    scin.addEventListener("input", (ev) => { state.commit.scope = ev.target.value; scheduleFormRender(); });
    form.appendChild(scin);
    // subject
    form.appendChild(el("label", { class: "fld", style: "margin:0" }, "Subject"));
    const subin = el("input", { type: "text", value: cm.subject || "",
      placeholder: "imperative, no trailing period" });
    subin.addEventListener("input", (ev) => { state.commit.subject = ev.target.value; scheduleFormRender(); });
    form.appendChild(subin);
    // body
    const bodyLabel = el("label", { class: "fld full", style: "margin:0" }, "Body (optional)");
    form.appendChild(bodyLabel);
    const bodyta = el("textarea", { class: "full", rows: "4",
      placeholder: "What changed and why" }, cm.body || "");
    bodyta.value = cm.body || "";
    bodyta.addEventListener("input", (ev) => { state.commit.body = ev.target.value; scheduleFormRender(); });
    form.appendChild(bodyta);
    // breaking
    const brk = el("div", { class: "full row" });
    const brkId = "commit-breaking";
    const brkcb = el("input", { type: "checkbox", id: brkId,
      "aria-label": "Mark as a breaking change" });
    if (cm.breaking) brkcb.setAttribute("checked", "checked");
    brkcb.addEventListener("change", (ev) => { state.commit.breaking = ev.target.checked; render(); });
    brk.appendChild(el("label", { class: "acc", for: brkId }, brkcb, "Breaking change (!)"));
    form.appendChild(brk);
    return form;
  }

  // Debounced re-render for the live preview so typing in a text field does not
  // rebuild the whole DOM on every keystroke (which would lose input focus).
  // Instead we update only the preview + counter nodes in place.
  function scheduleFormRender() {
    const { header, full } = commitMessageText();
    const prev = root.querySelector("#lrs-decision .preview");
    if (prev) prev.textContent = full;
    const cnt = root.querySelector("#lrs-decision .hdrcount");
    if (cnt) {
      cnt.textContent = "Header: " + header.length + "/72 chars";
      cnt.className = "hdrcount" + (header.length > 72 ? " over" : "");
    }
    // Re-evaluate the commit button's enabled state without a full render.
    const g = decisionGate();
    const over = header.length > 72;
    const subjOk = !!(state.commit.subject || "").trim();
    const canCommit = g.enabled && subjOk && !over;
    const btns = root.querySelectorAll("#lrs-decision button");
    const commitBtn = Array.from(btns).find((b) =>
      /Commit these changes|Commit anyway|Committing/.test(b.textContent || ""));
    if (commitBtn) {
      if (canCommit) commitBtn.removeAttribute("disabled");
      else commitBtn.setAttribute("disabled", "disabled");
    }
  }

  // Draft (or regenerate) the commit message via POST /commit-message.
  async function draftCommitMessage() {
    if (!state.repo) return;
    setBusy("commitmsg", true); state.commit.err = ""; render();
    try {
      const summary = commitFindingsSummary();
      const out = await api("/commit-message", { method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ repo: state.repo.path,
          findings_summary: summary,
          job_id: state.job ? state.job.job_id : "" }) });
      state.commit.draft = out;
      state.commit.type = out.type || "chore";
      state.commit.scope = out.scope || "";
      state.commit.subject = out.subject || "";
      state.commit.body = out.body || "";
      state.commit.breaking = !!out.breaking;
      setBusy("commitmsg", false); render();
    } catch (e) {
      setBusy("commitmsg", false);
      state.commit.err = "Draft failed: " + ((e && e.message) ? e.message : String(e));
      render();
    }
  }

  // A one-line findings summary fed to the drafter for context.
  function commitFindingsSummary() {
    const c = severityCounts();
    if (c.total === 0) return "no findings";
    return c.accepted + " accepted finding(s): " + c.critOpen + " critical, "
      + c.majorOpen + " major open";
  }

  // Commit the working-tree changes via POST /commit.
  async function doCommit() {
    if (!state.repo) return;
    const { full, header } = commitMessageText();
    if (!header.trim()) { state.commit.err = "write a subject first"; render(); return; }
    setBusy("commit", true); state.commit.err = ""; render();
    try {
      const hash = (state.commit.draft && state.commit.draft.diff_hash)
        || (state.job && state.job.diff_hash) || "";
      const out = await api("/commit", { method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ repo: state.repo.path, message: full,
          reviewed_diff_hash: hash,
          allow_open_findings: !!state.commit.anyway,
          job_id: state.job ? state.job.job_id : "" }) });
      state.commit.committed = { sha: out.sha, header: out.header };
      if (state.job) state.job.committed = state.commit.committed;
      setBusy("commit", false);
      setStatus("done", "Committed " + (out.sha || "").slice(0, 12) + " " + (out.header || ""));
      render();
    } catch (e) {
      setBusy("commit", false);
      const msg = (e && e.message) ? e.message : String(e);
      // A 409 hash mismatch is the common actionable case; surface it plainly.
      state.commit.err = "Commit failed: " + msg;
      render();
    }
  }

  // Reset the commit-decision substate (called when a new run starts or results
  // change so a stale draft never lingers across reviews).
  function resetCommit() {
    state.commit = { draft: null, type: "chore", scope: "", subject: "",
      body: "", breaking: false, anyway: false, committed: null, err: "" };
  }

  // Clipboard helper + a brief "Copied" flash on the button.
  function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text);
      }
    } catch (e) { /* best-effort */ }
  }
  function flashCopied(btn) {
    if (!btn) return;
    const old = btn.textContent;
    btn.textContent = "Copied";
    setTimeout(() => { try { btn.textContent = old; } catch (e) {} }, 1200);
  }

  function codeViewer(key, f) {
    const cv = state.codeView[key] || {};
    const box = el("div", { class: "codeview" });
    if (cv.loading) { box.appendChild(el("div", { class: "cvhead" }, el("span", { class: "spin" }, "Loading code…"))); return box; }
    if (cv.err) { box.appendChild(el("div", { class: "err", style: "margin:0" }, "Could not load code: " + cv.err)); return box; }
    const d = cv.data;
    if (!d) { box.appendChild(el("div", { class: "cvhead" }, "No code loaded.")); return box; }
    box.appendChild(el("div", { class: "cvhead" },
      d.path + "  ·  lines " + d.start + "–" + d.end + " of " + d.total));
    const table = el("table", { class: "code" });
    for (const ln of d.lines || []) {
      const tr = el("tr", ln.hit ? { class: "hit" } : {});
      tr.appendChild(el("td", { class: "ln" }, String(ln.n)));
      tr.appendChild(el("td", {}, ln.text === "" ? " " : ln.text));
      table.appendChild(tr);
    }
    box.appendChild(table);
    return box;
  }

  async function toggleCode(key, f) {
    const cur = state.codeView[key] || {};
    const open = !cur.open;
    state.codeView[key] = { ...cur, open };
    render();
    if (open && !cur.data && !cur.loading && state.repo) {
      state.codeView[key] = { open: true, loading: true };
      render();
      try {
        const q = "/file?repo=" + encodeURIComponent(state.repo.path)
          + "&path=" + encodeURIComponent(f.file || "")
          + "&line=" + encodeURIComponent(f.line || 0)
          + "&context=15";
        const data = await api(q);
        state.codeView[key] = { open: true, loading: false, data };
      } catch (e) {
        state.codeView[key] = { open: true, loading: false, err: (e && e.message) ? e.message : String(e) };
      }
      render();
    }
  }

  function explainViewer(key, f) {
    const ex = state.explain[key] || {};
    const box = el("div", { class: "explainbox" });
    if (ex.model) box.appendChild(el("div", { class: "fmeta", style: "margin:0 0 6px" }, "Model: " + ex.model));
    (ex.history || []).forEach((h) => {
      box.appendChild(el("div", { class: "qa" },
        el("div", { style: "font-weight:600;font-size:12px" }, "Q: " + h.q),
        el("div", { class: "ans" }, h.a)));
    });
    if (ex.answer && !ex.loading) box.appendChild(el("div", { class: "ans" }, ex.answer));
    if (ex.loading) box.appendChild(el("div", { class: "spin" }, "Asking the reviewer…"));
    if (ex.err) box.appendChild(el("div", { class: "err", style: "margin:6px 0 0" }, "Explain failed: " + ex.err));
    // follow-up input (only once an initial answer exists)
    if (ex.answer && !ex.loading) {
      const ta = el("textarea", { rows: "2", id: "fu-" + key.replace(/[^a-z0-9]/gi, ""),
        "aria-label": "Ask a follow-up question about this finding",
        placeholder: "Ask a follow-up about this finding…" });
      const send = el("button", { class: "mini", type: "button", style: "margin-top:6px",
        onclick: () => { const v = ta.value.trim(); if (v) askExplain(key, f, v); } }, "Ask");
      const wrap = el("div", { class: "qa" }, ta, el("div", {}, send));
      box.appendChild(wrap);
    }
    return box;
  }

  async function toggleExplain(key, f) {
    const cur = state.explain[key] || {};
    const open = !cur.open;
    state.explain[key] = { ...cur, open };
    render();
    // Fetch the initial explanation the first time it is opened.
    if (open && !cur.answer && !cur.loading) askExplain(key, f, "");
  }

  // Ask (or follow up on) an explanation for one finding. An empty question is
  // the initial explain; a non-empty one is a follow-up. Prior exchanges are
  // sent as `history` so the reviewer keeps context, and are shown above the
  // latest answer.
  async function askExplain(key, f, question) {
    const cur = state.explain[key] || {};
    state.explain[key] = { ...cur, open: true, loading: true, err: "" };
    render();
    // History sent to the backend = all prior exchanges. For a follow-up, the
    // current answer + the question that produced it become one more exchange.
    const history = (cur.history || []).slice();
    if (question && cur.answer) {
      history.push({ q: cur.lastQ || "Explain this finding", a: cur.answer });
    }
    try {
      const out = await api("/explain", { method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ repo: state.repo ? state.repo.path : "", finding: f,
          question, history }) });
      if (!out.ok) throw new Error(out.error || "explain failed");
      state.explain[key] = {
        open: true, loading: false, model: out.model,
        history,                       // prior exchanges shown above
        answer: out.answer,            // the latest answer
        lastQ: question || "Explain this finding",
        err: "",
      };
      render();
    } catch (e) {
      state.explain[key] = { ...state.explain[key], loading: false,
        err: (e && e.message) ? e.message : String(e) };
      render();
    }
  }

  function showTab() {
    const body = root.querySelector("#lrs-tabbody");
    if (!body) return;
    body.innerHTML = "";
    const nAcc = acceptedFindings().length;
    const accNote = () => el("p", { class: "muted", style: "margin:0 0 8px;font-size:11.5px" },
      "Built from " + nAcc + " accepted finding(s). Change the triage above and re-run to update.");
    if (state.tab === "report") {
      const nFindings = state.findings.length;
      // Zero findings: show a clear, themed empty state (files/bytes/lanes
      // reviewed) instead of the vendored report's bare "N clean" line.
      if (state.html && nFindings === 0) {
        const j = state.job || {};
        const files = j.file_count || ((state.record && state.record.files) ? state.record.files.length : 0);
        const bytes = j.diff_bytes || (state.record && state.record.diff_bytes) || 0;
        const lanes = (j.lanes && j.lanes.length) || 0;
        const parts = [];
        parts.push(files + " file" + (files === 1 ? "" : "s"));
        parts.push(bytes.toLocaleString() + " diff byte" + (bytes === 1 ? "" : "s"));
        if (lanes) parts.push("reviewed across " + lanes + " lane" + (lanes === 1 ? "" : "s"));
        const empty = el("div", { class: "reportempty" });
        empty.appendChild(el("p", { class: "big" }, "No findings"));
        empty.appendChild(el("p", { class: "det" }, parts.join(" · ")));
        body.appendChild(empty);
      } else if (state.html) {
        const f = el("iframe", { class: "report", sandbox: "allow-same-origin",
          title: "Focus Report", scrolling: "no", style: "height:420px" });
        body.appendChild(f);
        // Wrap the vendored report fragment in a themed document so it matches
        // the app (variables + system sans font + card styling) instead of
        // rendering as bare black-on-white serif. Content itself is unchanged.
        f.srcdoc = reportSrcDoc(state.html, resolveTheme(state.themePref));
        // Auto-size the iframe to its content so there is no huge empty white
        // box and no inner scrollbar. Re-measure on load and once more shortly
        // after (fonts/details layout settle).
        const fit = () => {
          try {
            const d = f.contentDocument;
            if (d && d.body) {
              const h = Math.max(d.body.scrollHeight, d.documentElement.scrollHeight);
              if (h > 0) f.style.height = (h + 8) + "px";
            }
          } catch (e) { /* cross-origin guard / not ready — keep fallback height */ }
        };
        f.addEventListener("load", () => { fit(); setTimeout(fit, 120); });
      } else {
        body.appendChild(accNote());
        body.appendChild(busyButton("report", { label: "Render Focus Report",
          busyLabel: "Rendering…", onclick: renderReport }));
      }
    } else if (state.tab === "ndjson") {
      body.appendChild(accNote());
      body.appendChild(busyButton("ndjson", { label: "Generate NDJSON",
        busyLabel: "Generating…", cls: "ghost", onclick: exportNdjson }));
      if (state.ndjson) body.appendChild(el("pre", {}, state.ndjson));
    } else if (state.tab === "fix") {
      body.appendChild(accNote());
      body.appendChild(busyButton("fix", { label: "Build coordinated fix plan",
        busyLabel: "Building fix plan…", cls: "ghost", onclick: buildFix }));
      if (state.autofix) {
        const b = state.autofix.stage_b || {};
        body.appendChild(el("p", { style: "margin:10px 0 4px;font-weight:600" }, "Stage B — coordinated plan"));
        body.appendChild(el("p", { class: "muted" }, b.summary || ""));
        body.appendChild(el("pre", {}, JSON.stringify(state.autofix, null, 2)));
      }
    }
  }

  function showError(e) {
    const old = root.querySelector(".err");
    if (old) old.remove();
    root.insertBefore(errBox(e), root.children[1] || null);
  }

  async function loadRepos(parent) {
    if (!parent) { showError(new Error("enter an absolute folder path")); return; }
    setBusy("survey", true);
    state.surveyErr = "";
    setStatus("busy", "Surveying repos in " + parent + "…");
    render();
    try {
      const out = await api("/survey?parent=" + encodeURIComponent(parent));
      state.parent = out.parent;
      state.repos = out.repos || [];              // survey records (with .scopes)
      state.surveyEmpty = out.empty || [];        // names with nothing to review
      state.repo = null; state.record = null; state.review = null;
      state.findings = []; state.report = null; state.html = ""; state.autofix = null; state.ndjson = "";
      state.branches = []; state.base = ""; state.detectedBase = ""; state.baseNote = ""; state.branchesRepo = null;
      stopPoll(); state.job = null;
      // best-effort: remember the folder
      api("/config", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ parent_folder: state.parent }) }).catch(() => {});
      const reviewable = state.repos.filter((r) => r.reviewable).length;
      setStatus("done", "Surveyed " + parent + " — " + reviewable + " repo(s) with something to review.");
      persist();
      setBusy("survey", false);
      render();
    } catch (e) {
      state.surveyErr = (e && e.message) ? e.message : String(e);
      setBusy("survey", false);
      setStatus("err", "Survey failed: " + state.surveyErr);
      render();
    }
  }

  function stopPoll() {
    if (state.jobPoll) { clearInterval(state.jobPoll); state.jobPoll = null; }
  }

  // Step 3 lens picker: one checkbox per lane of the mode's catalog, pre-ticked
  // with the scope's default set. Shows the cost rate (panel) and which scope a
  // lens is made for, so the choice is informed.
  function lanePicker(em) {
    const cat = laneCatalog(em);
    const box = el("div", { style: "margin-top:8px" });
    if (!cat.length) return box;  // older backend: no catalog, no picker
    const sel = selectedLaneIds();
    const defs = defaultLaneIds(state.scope, em);
    const custom = Array.isArray(state.laneSel[laneKey()]);
    box.appendChild(el("label", { class: "fld" },
      "Lenses for the " + (SCOPE_NAMES[state.scope] || state.scope) + " ("
      + sel.length + " of " + cat.length + " selected"
      + (custom ? ", custom" : ", default for this scope") + ")"));
    for (const l of cat) {
      const cbId = "lrs-lane-" + em + "-" + l.id;
      const cb = el("input", { type: "checkbox", id: cbId });
      if (sel.includes(l.id)) cb.setAttribute("checked", "checked");
      cb.addEventListener("change", (ev) => toggleLane(l.id, ev.target.checked));
      const chain = (l.chain && l.chain.length)
        ? (" → " + l.chain.map((c) => c.label).join(" → ")) : "";
      const meta = [];
      if (em === "panel" && l.model) {
        meta.push(l.model + ", " + (l.rate == null ? "?" : l.rate + "×") + " credit");
      }
      if (l.best_for) {
        meta.push("made for the " + (SCOPE_NAMES[l.best_for] || l.best_for));
      }
      if (defs.includes(l.id)) meta.push("default here");
      box.appendChild(el("div", { class: "b", style: "margin:3px 0;display:flex;gap:6px;align-items:flex-start" },
        cb,
        el("label", { for: cbId, style: "cursor:pointer" },
          l.label + chain,
          meta.length ? el("span", { class: "muted", style: "font-size:11px" },
            "  [" + meta.join(" · ") + "]") : null)));
    }
    if (custom) {
      box.appendChild(el("button", { type: "button", class: "ghost",
        style: "margin-top:4px", onclick: resetLanes }, "Reset to this scope's default lenses"));
    }
    if (em === "panel") {
      box.appendChild(el("p", { class: "muted", style: "margin:4px 0 0;font-size:11px" },
        "Cost hint = each model's credit rate multiplier from kiro-cli --list-models."));
    }
    return box;
  }

  // Toggle a lane's "Show prompt" panel, lazily fetching the EXACT prompt sent
  // to that lane from GET /prompt (auth-gated, text/plain) the first time.
  async function toggleLanePrompt(laneId) {
    const open = !state.lanePromptOpen[laneId];
    state.lanePromptOpen[laneId] = open;
    render();
    if (open && !state.lanePrompt[laneId] && state.repo) {
      const sendsBase = state.scope === "branch" || state.scope === "staged";
      const em = effectiveMode();
      let q = "/prompt?repo=" + encodeURIComponent(state.repo.path)
        + "&scope=" + encodeURIComponent(state.scope)
        + "&mode=" + encodeURIComponent(em)
        + "&lane=" + encodeURIComponent(laneId);
      if (sendsBase && state.base) q += "&base=" + encodeURIComponent(state.base);
      try {
        const txt = await api(q);
        state.lanePrompt[laneId] = typeof txt === "string" ? txt : JSON.stringify(txt);
      } catch (e) {
        state.lanePrompt[laneId] = "Could not load prompt: " + (e && e.message ? e.message : e);
      }
      render();
    }
  }

  // Start a parallel review run: POST /run kicks off one reviewer lane per
  // aspect and returns a job_id immediately; pollJob then polls GET /run every
  // ~2s until every lane is terminal, at which point the merged findings +
  // Focus Report are populated and the results tabs render.
  async function runReview() {
    if (!state.repo) return;
    // The lens catalog must be loaded so the user's lens choice is sent (the
    // step-2 buttons can start a run before step 3 ever fetched it).
    await ensurePanel();
    const sendsBase = state.scope === "branch" || state.scope === "staged";
    const em = effectiveMode();
    const body = { repo: state.repo.path, scope: state.scope, mode: em };
    if (sendsBase && state.base) body.base = state.base;
    if (laneCatalog(em).length) {
      const lanes = selectedLaneIds();
      if (!lanes.length) {
        // Checked before stopPoll so a running job keeps its live progress.
        setStatus("err", "Pick at least one lens in step 3, then Run review.");
        return;
      }
      body.lanes = lanes;
    }
    stopPoll();
    // Reset any prior results.
    state.findings = []; state.report = null; state.html = ""; state.autofix = null;
    state.ndjson = ""; state.job = null;
    state.laneRawOpen = {}; state.lanePromptOpen = {}; state.lanePrompt = {};
    state.laneStepsOpen = {}; state.droppedOpen = false; state.laneXscriptOpen = {};
    resetCommit();
    setBusy("run", true);
    setStatus("busy", "Starting " + (em === "panel" ? "lens panel" : "review") + " on " + state.repo.name + " (" + state.scope + ")…");
    render();
    try {
      const out = await api("/run", { method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body) });
      state.job = {
        job_id: out.job_id, mode: out.mode, requested_mode: out.requested_mode || "",
        scope: out.scope, repo: out.repo,
        status: "queued", error: "", partial: false,
        lanes: (out.lanes || []).map((l) => ({ ...l, status: "queued", findings: 0, error: "" })),
      };
      state.tab = "report";
      setBusy("run", false);
      // clear any scope-start busy flag that kicked this off
      Object.keys(state.busy).forEach((k) => { if (k.indexOf("start:") === 0) delete state.busy[k]; });
      setStatus("busy", "Reviewing: 0/" + (state.job.lanes.length || 0) + " lanes done");
      persist();
      render();
      // Scroll the lane progress panel into view once it is in the DOM.
      scrollToLanes();
      pollJob();
    } catch (e) {
      setBusy("run", false);
      Object.keys(state.busy).forEach((k) => { if (k.indexOf("start:") === 0) delete state.busy[k]; });
      if (e.status === 409 && e.payload && Array.isArray(e.payload.candidates)) {
        state.branches = e.payload.candidates;
        state.branchesRepo = state.repo.path;
        if (!state.base) state.base = state.detectedBase || (state.branches[0] || "");
        state.baseNote = "Ambiguous base branch — pick one from the dropdown above, then Run again.";
        setStatus("idle", "");
        render();
      } else { setStatus("err", "Run failed: " + ((e && e.message) ? e.message : String(e))); showError(e); }
    }
  }

  function pollJob() {
    stopPoll();
    state.jobPoll = setInterval(async () => {
      if (!state.job) { stopPoll(); return; }
      try {
        const v = await api("/run?id=" + encodeURIComponent(state.job.job_id));
        state.job = v;
        // status bar: X/Y lanes done while running.
        const lanes = v.lanes || [];
        const doneN = lanes.filter((l) => ["done", "failed", "unparsed", "skipped", "interrupted"].includes(l.status)).length;
        if (v.all_terminal) {
          stopPoll();
          // Populate the results directly from the merged run output.
          state.findings = v.findings || [];
          state.report = v.report || null;
          state.html = v.html || "";
          state.autofix = null; state.ndjson = "";
          // Restore any persisted triage choices for this job, else seed defaults.
          if (v.triage && Object.keys(v.triage).length) state.accepted = { ...v.triage, ...state.accepted };
          // Decision step: a fresh run has no commit yet; reflect any recorded one.
          resetCommit();
          if (v.committed) state.commit.committed = v.committed;
          const nf = state.findings.length;
          setStatus(v.partial ? "err" : "done",
            (v.partial ? "Done (some lanes failed) — " : "Done — ") + nf + " finding(s).",
            nf > 0);
          refreshRecent();
          persist();
        } else {
          setStatus("busy", "Reviewing: " + doneN + "/" + lanes.length + " lanes done");
        }
        render();
      } catch (e) {
        stopPoll();
        if (state.job) state.job.error = (e && e.message) ? e.message : String(e);
        setStatus("err", "Review polling failed: " + ((e && e.message) ? e.message : String(e)));
        render();
      }
    }, 2000);
  }

  // Scroll helpers — bring the lane progress panel / the results into view.
  function scrollToLanes() {
    try {
      const n = root.querySelector("#lrs-lanes");
      if (n && n.scrollIntoView) n.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) { /* noop */ }
  }
  function scrollToResults() {
    try {
      const n = root.querySelector("#lrs-tabbody") || root.querySelector("#lrs-lanes");
      if (n && n.scrollIntoView) n.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) { /* noop */ }
  }

  // Fetch the recent-reviews list (GET /jobs). Best-effort; never throws to UI.
  async function refreshRecent() {
    try {
      const out = await api("/jobs");
      state.recent = (out && out.jobs) || [];
    } catch (e) { /* recent list is optional chrome */ }
  }

  // Reopen a past review from the Recent-reviews list: fetch the full job
  // (results included) and render it exactly like a just-finished run. If the
  // job is still running, reattach the live poller.
  async function reopenJob(jobId, allowLocalFallback) {
    setStatus("busy", "Reopening review " + String(jobId).slice(0, 8) + "…");
    render();
    try {
      const v = await api("/jobs?id=" + encodeURIComponent(jobId));
      state.job = v;
      state.tab = state.tab || "report";
      state.laneRawOpen = {}; state.lanePromptOpen = {}; state.lanePrompt = {};
      state.laneXscriptOpen = {}; state.laneStepsOpen = {}; state.droppedOpen = false;
      if (v.all_terminal) {
        state.findings = v.findings || [];
        state.report = v.report || null;
        state.html = v.html || "";
        state.autofix = null; state.ndjson = "";
        if (v.triage && Object.keys(v.triage).length) state.accepted = { ...v.triage };
        resetCommit();
        if (v.committed) state.commit.committed = v.committed;
        const nf = state.findings.length;
        setStatus(v.status === "interrupted" ? "err" : "done",
          v.status === "interrupted"
            ? "This review was interrupted by a gateway restart."
            : "Reopened — " + nf + " finding(s).", nf > 0);
        persist();
        render();
      } else {
        // Still running (or reattaching after a reload) — resume polling.
        setStatus("busy", "Reattaching to running review…");
        persist();
        render();
        pollJob();
      }
    } catch (e) {
      // Backend could not serve the job (old backend with no /jobs route, or a
      // gateway restart that dropped the in-memory job). If we have a local
      // snapshot of this job's results, show it instead of a blank page.
      if (allowLocalFallback && renderSnapshotFallback(jobId)) return;
      setStatus("err", "Could not reopen review: " + ((e && e.message) ? e.message : String(e)));
      render();
    }
  }

  // Fallback display: re-render the last COMPLETED results from the local
  // snapshot cache when the backend cannot serve them. Returns true if a usable
  // snapshot was shown. `wantJobId` (when given) must match the snapshot's job,
  // so we never show a stale result for a different job.
  function renderSnapshotFallback(wantJobId) {
    const snap = loadResultsSnapshot();
    if (!snap) return false;
    if (wantJobId && snap.jobId && snap.jobId !== wantJobId) return false;
    if (!snap.html && !(snap.findings && snap.findings.length)) return false;
    state.findings = snap.findings || [];
    state.html = snap.html || "";
    state.report = null; state.autofix = null; state.ndjson = "";
    if (snap.accepted && typeof snap.accepted === "object") state.accepted = snap.accepted;
    if (snap.tab) state.tab = snap.tab;
    resetCommit();
    // A minimal job stand-in so the empty-state counts still render.
    state.job = { job_id: snap.jobId || "", file_count: snap.fileCount || 0,
      diff_bytes: snap.diffBytes || 0,
      lanes: Array.from({ length: snap.laneCount || 0 }, () => ({ status: "done" })),
      all_terminal: true, status: "done" };
    const nf = state.findings.length;
    const note = snap._capped
      ? " (cached locally" + (snap._capped === "html" ? ", report re-render needed"
          : snap._capped === "truncated" ? ", finding list truncated" : "") + ")"
      : " (from local cache)";
    setStatus("done",
      "Showing your last results" + note + " — backend copy unavailable"
      + (snap.html ? "" : "; open Focus Report to re-render") + ". " + nf + " finding(s).",
      nf > 0);
    render();
    return true;
  }

  async function runScope() {
    if (!state.repo) return;
    // Only the base-resolving scopes send a base; working ignores it.
    const sendsBase = state.scope === "branch" || state.scope === "staged";
    const body = { repo: state.repo.path, scope: state.scope };
    if (sendsBase && state.base) body.base = state.base;
    setBusy("scope", true);
    setStatus("busy", "Building diff record for " + state.repo.name + " (" + state.scope + ")…");
    render();
    try {
      const out = await api("/scope", { method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body) });
      state.record = out.record; state.review = { review_task: out.review_task, analysis: out.analysis };
      state.findings = []; state.report = null; state.html = ""; state.autofix = null; state.ndjson = "";
      setBusy("scope", false);
      setStatus("done", "Diff record built: " + ((out.record && out.record.files ? out.record.files.length : 0)) + " file(s).");
      render();
    } catch (e) {
      setBusy("scope", false);
      if (e.status === 409 && e.payload && Array.isArray(e.payload.candidates)) {
        // Ambiguous base: surface the candidates in the picker instead of a
        // dead-end message. The user chooses one and re-runs.
        state.branches = e.payload.candidates;
        state.branchesRepo = state.repo.path;
        if (!state.base) state.base = state.detectedBase || (state.branches[0] || "");
        state.baseNote = "Ambiguous base branch — pick one from the dropdown above, then Build again.";
        setStatus("idle", "");
        render();
      } else { setStatus("err", "Build failed: " + ((e && e.message) ? e.message : String(e))); showError(e); }
    }
  }

  // Select a repo + one of its available scopes from the repo list, and start
  // the review immediately (same path as the Run review button). For an
  // ambiguous branch base, select the repo + branch scope and open the base
  // picker instead of starting, so the user can choose a base first.
  function startScopeReview(repo, scopeId) {
    // Immediate busy feedback on the clicked scope-start button.
    setBusy("start:" + repo.path + ":" + scopeId, true);
    // Keep the review mode the user picked in step 3 when they start the SAME
    // scope from here. Only a different scope falls back to its default mode.
    // (Before, this always reset the mode, so a step-3 "Lens panel" choice was
    // lost and every run used the scope default.)
    const keepMode = state.scope === scopeId;
    // Selecting a different repo resets the branch/base picker state.
    if (!state.repo || state.repo.path !== repo.path) {
      state.branches = []; state.base = ""; state.detectedBase = "";
      state.baseNote = ""; state.branchesRepo = null;
    }
    state.repo = repo;
    state.scope = scopeId;
    const sc = (repo.scopes || {})[scopeId] || {};
    // A different scope starts from its own default mode.
    if (!keepMode) state.mode = "";
    if (scopeId === "branch" || scopeId === "staged") {
      if (sc.ambiguous_base) {
        // Can't start yet — surface the candidates and open the base picker.
        setBusy("start:" + repo.path + ":" + scopeId, false);
        state.branches = (sc.candidates && sc.candidates.length) ? sc.candidates : [];
        state.branchesRepo = repo.path;
        if (state.branches.length) {
          if (!state.base) state.base = state.detectedBase || state.branches[0];
          state.baseNote = "Ambiguous base branch — pick one from the dropdown, then Run review.";
          render();
        } else {
          // No inline candidates: load them from /branches, which opens the picker.
          state.baseNote = "Choose a base branch to compare against.";
          render();
          ensureBranches(true);
        }
        return;
      }
      // Prefer the base the survey already resolved for this scope.
      if (sc.base) { state.base = sc.base; state.branchesRepo = repo.path; }
    }
    render();
    runReview();
  }

  function ingestFindings() {
    const ta = root.querySelector("#lrs-findings");
    if (!ta) return;
    try {
      const parsed = JSON.parse(ta.value || "{}");
      const findings = Array.isArray(parsed) ? parsed
        : Array.isArray(parsed.findings) ? parsed.findings : [];
      if (!findings.length) throw new Error("no findings array in the JSON");
      state.findings = findings;
      state.report = null; state.html = ""; state.autofix = null; state.ndjson = "";
      state.tab = "report"; render();
    } catch (e) { showError(new Error("could not parse findings JSON: " + e.message)); }
  }

  async function renderReport() {
    setBusy("report", true); render();
    try {
      const rec = {
        change_id: (state.review && state.review.analysis && state.review.analysis.target
          && state.review.analysis.target.change_id) || "LOCAL",
        title: state.repo ? (state.repo.name + " · " + state.scope) : "review",
        files: (state.record && state.record.files) || [],
        findings: acceptedFindings(),
        phase1: { gate_verdict: "PASS", design_risk: "low" },
      };
      const out = await api("/review", { method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ records: [rec] }) });
      state.report = out.report; state.html = out.html;
      setBusy("report", false); render();
    } catch (e) { setBusy("report", false); showError(e); render(); }
  }

  async function exportNdjson() {
    setBusy("ndjson", true); render();
    try {
      const txt = await api("/ndjson", { method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ findings: acceptedFindings() }) });
      state.ndjson = typeof txt === "string" ? txt : JSON.stringify(txt);
      setBusy("ndjson", false); render();
    } catch (e) { setBusy("ndjson", false); showError(e); render(); }
  }

  async function buildFix() {
    setBusy("fix", true); render();
    try {
      state.autofix = await api("/autofix", { method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ findings: acceptedFindings() }) });
      setBusy("fix", false); render();
    } catch (e) { setBusy("fix", false); showError(e); render(); }
  }

  // initial: restore persisted UI state, then hydrate from the server.
  //  1. load config (parent folder + theme) — the server-side defaults.
  //  2. overlay the locally-persisted selection (folder/repo/scope/base/mode +
  //     triage) so leaving and re-entering the page lands where the user was.
  //  3. fetch the Recent-reviews list.
  //  4. if a folder was remembered, re-survey it so the repo list is populated
  //     and the remembered repo can be re-selected.
  //  5. if a job id was stored, reopen it — reattaching the live poller if it is
  //     still running, or rendering its finished/interrupted result.
  async function restore() {
    const saved = pickRestore(loadUiState());
    // 0) apply the locally-persisted selection FIRST, before any render, so the
    //    initial paint reflects where the user was — never an empty default that
    //    a later persist() could write back over the saved blob.
    if (saved.themePref) state.themePref = saved.themePref;
    if (saved.parent) state.parent = saved.parent;
    if (saved.scope) state.scope = saved.scope;
    if (saved.base) state.base = saved.base;
    if (saved.mode) state.mode = saved.mode;
    if (saved.laneSel) state.laneSel = saved.laneSel;
    if (saved.tab) state.tab = saved.tab;
    if (saved.accepted) state.accepted = saved.accepted;
    // 0b) re-display the cached repo list immediately (survives an old/failed
    //     /survey), and re-select the saved repo from it.
    if (saved.repos && saved.repos.length) {
      state.repos = saved.repos;
      state.surveyEmpty = saved.surveyEmpty || [];
      if (saved.repoPath) {
        const r = state.repos.find((x) => x.path === saved.repoPath);
        if (r) state.repo = r;
      }
    }
    render();
    // 1) server-side config defaults (parent folder + theme) — do not clobber a
    //    saved local selection with them.
    try {
      const out = await api("/config");
      const cfg = (out && out.config) || {};
      if (!saved.parent && cfg.parent_folder) state.parent = cfg.parent_folder;
      if (!saved.themePref && cfg.theme) state.themePref = cfg.theme;
    } catch (e) { /* defaults are fine */ }
    render();
    // 2) recent-reviews list (best-effort; no /jobs on an old backend).
    await refreshRecent();
    render();
    // 3) re-survey the remembered folder so the repo list is authoritative and
    //    the remembered repo is re-selected. If it fails, the cached list from
    //    step 0b stays on screen.
    if (state.parent) {
      try {
        const out = await api("/survey?parent=" + encodeURIComponent(state.parent));
        state.parent = out.parent;
        state.repos = out.repos || [];
        state.surveyEmpty = out.empty || [];
        if (saved.repoPath) {
          const r = state.repos.find((x) => x.path === saved.repoPath);
          if (r) {
            state.repo = r;
            if (state.scope === "branch" || state.scope === "staged") ensureBranches();
          }
        }
        render();
      } catch (e) { /* the folder may be gone; keep the cached list + selection */ }
    }
    // 4) restore the last job's results. Try the backend first (authoritative,
    //    reattaches a live poller); if it cannot serve the job (old backend / no
    //    /jobs route / restart dropped it), fall back to the local snapshot so
    //    the user still sees their last results instead of a blank page.
    if (saved.jobId) {
      await reopenJob(saved.jobId, /*allowLocalFallback=*/true);
    } else {
      // No job id but a cached result exists (e.g. saved before /jobs existed):
      // show it so the page is not blank.
      renderSnapshotFallback(null);
    }
  }
  restore();

  return () => { stopPoll(); container.innerHTML = ""; };
}

// Default export: the React component the dashboard app host renders (see the
// HOST CONTRACT note at the top). It owns a single <div> and runs the
// imperative `mount` builder into it exactly once per mount, tearing it down on
// unmount. StrictMode double-invokes effects in dev, so the cleanup fully
// resets the node and the next effect run rebuilds from scratch — no leak, no
// double render.
export default function LocalReviewSage() {
  const hostRef = useRef(null);
  useEffect(() => {
    const node = hostRef.current;
    if (!node) return undefined;
    let teardown;
    try {
      teardown = mount(node);
    } catch (e) {
      // Never let a build error bubble as an unhandled render crash — surface it
      // in place instead, mirroring the app's own inline error style.
      node.textContent = "Local Review Sage failed to initialize: "
        + (e && e.message ? e.message : String(e));
    }
    return () => {
      try { if (typeof teardown === "function") teardown(); } catch { /* noop */ }
      if (node) node.innerHTML = "";
    };
  }, []);
  // A plain block container; the imperative builder injects its own <style> and
  // themed root inside it. style keeps it filling the app page area.
  return _jsx("div", {
    ref: hostRef,
    style: { minHeight: "100%", width: "100%" },
  });
}
