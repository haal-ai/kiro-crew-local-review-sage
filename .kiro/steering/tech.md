---
inclusion: always
---

# Technology — kiro-crew-local-review-sage

> Orientation summary; verify against `app.json`, `install.sh` and the source.
> Dependencies below are **declared or imported**, not proof of a tested install.

## Stack

- **App:** `local-review-sage` ("Local Review Sage") **v0.1.1**, author `kirocrew`, license MIT.
- **Backend:** Python, loaded **in the gateway process** through
  `backend.hooks.routes = backend.routes:register_routes`. Routes under `/api/apps/local-review-sage`.
- **Engine:** vendored `sage_lib/` (pipeline, report, blast_radius, review_driver, review_pool,
  store, results, learning, followup, discovery, adapters).
- **UI:** `ui/index.mjs` (page `/local-review-sage`, theme-aware dark/light) + `ui/icon.svg`.
- **Skills:** `skills/local-review`, `skills/sage-review`, `skills/learn-from-sage`.

## Key dependencies

- **Command:** `git` (declared in `app.json`; `install.sh` exits with an error if it is missing).
- **No** `requirements.txt` or venv. `install.sh` says: nothing to pip, it uses the gateway's Python.
- Uses gateway modules: `kiro_crew.acp.runtime.AcpRuntime` (one kiro-cli subprocess per batch,
  one session per review task), `kiro_crew.security`, `kiro_crew.sandbox`, `kiro_crew.config`, `aiohttp`.
- Model calls go through kiro-cli / Kiro Crew; the lens panel maps lanes to a Claude-family and a
  GPT-family model (`panel_models` in config).

## External services

- **None by design.** `network: false`. No GitHub, no `gh`.
- Code reviews run on models through the local kiro-cli runtime (the model provider is outside this app).

## Permissions (`app.json`)

- `network: false`, `storage: true`.
- `api`: `/api/apps/local-review-sage[/*]`.
- `mcpTools`: `read`, `glob`, `grep`.
- No `spawn`, `terminal` or `cron` entries. Third-party app: must be trusted, then gateway restart.

## Persistence

- `<app>/data/config.json` — `parent_folder`, `sensitive_globs`, `theme`, model settings.
  Seeded by `install.sh`; the default `parent_folder` is a guess (`$HOME/repos/personal`, `$HOME/repos`, …).
- `<app>/data/jobs/` — background review jobs and their results.
- Both are gitignored. `.commitmsg.txt`, `.pytest_tmp/` are also gitignored scratch.

## Developer commands (declared — not verified here)

- Tests: `pytest tests` (11 test files; no pytest config file at root).
- Install: `kirocrew app install <repo>` → `bash install.sh` runs on install and update.
