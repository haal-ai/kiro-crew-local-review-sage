---
inclusion: always
---

# Structure — kiro-crew-local-review-sage

> Orientation to the layout as read on 2026-10-05.

## Git state (when this file was written)

- Branch: **`master`**. Last commit: `3de09df` 2026-09-29 — "fix: dispatch arity, panel on every scope, complete commit message".
- **Uncommitted work:** modified `backend/routes.py`, `backend/scope.py`, `lenses/NOTICE`,
  `tests/test_explain_mode_commitmsg.py`, `tests/test_lens_panel.py`, `ui/index.mjs`;
  untracked `lenses/commit-hygiene.md`, `lenses/compat-migration.md`, `lenses/wip-hygiene.md`,
  `tests/test_scope_lenses.py`. Confirm with the author before branching from it.

## Top-level layout

```
kiro-crew-local-review-sage/
├─ app.json            # KiroCrew manifest (permissions, skills, UI page, git dependency)
├─ README.md           # scopes, base detection, HTTP API, autofix, security
├─ install.sh          # self-heal installer: checks git, seeds data/config.json
├─ backend/
│  ├─ scope.py         # the three git scopes + base detection (arg-list git, no shell)
│  └─ routes.py        # all routes: repos, survey, scope, run/jobs, review, explain, commit, ndjson, autofix
├─ sage_lib/           # VENDORED Code Review Sage engine (deterministic helpers + review runner)
├─ lenses/             # review lens prompts, adapted from KiroCrew .github/review-prompts (see NOTICE)
├─ skills/             # local-review (own procedure), sage-review + learn-from-sage (vendored)
├─ crew/               # local-review-conductor.md — crew-member persona
├─ docs/               # overview + comparison with CodeRabbit
├─ ui/                 # index.mjs (dashboard page), icon.svg
├─ tests/              # 11 pytest files (scopes, lenses, triage, jobs, UX state, report style …)
├─ data/               # RUNTIME (gitignored): config.json, jobs/
└─ .kiro/steering/     # product.md, tech.md, structure.md (this orientation)
```

## Where to look

| Capability | Entry file / function |
|---|---|
| Route table | `backend/routes.py: register_routes` |
| Scopes, diff, base detection | `backend/scope.py` (`_git`, `list_repos`, `list_branches`, `_upstream`) |
| Untrusted-data fencing | `backend/routes.py: fence_untrusted` |
| Run a review / background jobs | `backend/routes.py: _handle_run_post`, `_handle_jobs` → `sage_lib/review_driver.py`, `review_pool.py` |
| Lens panel merge | `backend/routes.py: merge_lane_findings`; prompts in `lenses/` |
| Focus Report | `sage_lib/report.py` |
| Blast-radius signals | `sage_lib/blast_radius.py` |
| NDJSON export / autofix | `backend/routes.py: _handle_ndjson`, `_handle_autofix` |
| Explain / commit message / commit | `backend/routes.py: _handle_explain`, `_handle_commit_message`, `_handle_commit` |
| Config | `backend/routes.py: _data_dir`, `_handle_config_get/post` |
| Dashboard UI | `ui/index.mjs` |

## Boundaries and conventions

- `sage_lib/` and the vendored skills are copies of Code Review Sage. Some docstrings still name
  GitHub PRs and the `code-review-sage` data path; the app's own data path is `<app>/data/`.
- Keep `fence_untrusted` and arg-list git when changing `backend/`.
