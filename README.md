# Local Review Sage

<!-- kirocrew-install-block -->
> **This is a Kiro Crew app.** It is not a standalone program — it installs into a Kiro Crew instance and is driven from the dashboard/chat.

## Install (Kiro Crew)

```bash
# 1. Clone this repo, then cd into it
git clone <this repo URL> && cd <repo>

# 2. Install the app from the cloned directory
kirocrew app install .

# 3. Enable it
kirocrew app enable local-review-sage

# 4. Trust it (third-party apps are disabled by default)
#    Dashboard: Settings > Security > trust "local-review-sage"
#    OR add "local-review-sage" to agent.apps_trusted in ~/.kiro/crew/config.json
#    (edit config.json from a normal editor, NOT inside Kiro Crew), then restart the gateway.
```

Verify with `kirocrew app list` (should show `local-review-sage`). After enable + trust + gateway restart the app is live.

---

Reviews a **folder of LOCAL git repositories** across three git scopes — with no
GitHub, no pull request, and no `gh` CLI. It reuses a **vendored** copy of the
Code Review Sage engine (`sage_lib/`), so it stands entirely alone: it has zero
dependency on the built-in Code Review Sage app.

## The three scopes

| Scope     | What it reviews                              | Diff                                | Stated intent           | Depth |
|-----------|----------------------------------------------|-------------------------------------|-------------------------|-------|
| `working` | Tracked-but-uncommitted changes              | `git diff HEAD`                     | none                    | Light — correctness / obvious bugs only |
| `staged`  | Local commits not yet pushed                 | `git diff <upstream>..HEAD` (or `<base>..HEAD`) | commit messages | Medium — 9 code dimensions + commit-message↔diff fidelity |
| `branch`  | The whole feature branch vs its origin       | `git diff <base>...HEAD` (merge-base) | branch name + `git log` | Deep — 10 dimensions incl. design + blast-radius + scope-creep |

**Base (origin) detection**, first hit wins: explicit `--base` → upstream
`@{upstream}` → closest `merge-base` among `main/master/develop/trunk` (fewest
commits HEAD→merge-base wins) → reflog "Created from X" → else the candidate list
is returned so the caller/UI can ask.

## Layout

```
app.json                     # manifest (validated against the real AppManifest)
backend/
  scope.py                   # the three git scopes + base detection (arg-list git, no shell)
  routes.py                  # repo listing, scope→engine review, NDJSON, 2-stage autofix
sage_lib/                    # VENDORED engine (pipeline, report, blast_radius, adapters, …)
skills/
  local-review/SKILL.md      # the self-contained procedure that wraps the engine
  sage-review/               # vendored reviewer skill
  learn-from-sage/           # vendored learning skill
crew/local-review-conductor.md  # crew-member persona ("review my working tree in <path>")
ui/index.mjs                 # dashboard page (theme-aware, dark/light switch)
ui/icon.svg
install.sh                   # self-heal installer; seeds data/config.json with absolute paths
```

## HTTP API (same-origin authed)

- `GET  /api/apps/local-review-sage/config` — read config
- `POST /api/apps/local-review-sage/config` — save `{parent_folder, sensitive_globs, theme}`
- `GET  /api/apps/local-review-sage/repos?parent=<abs dir>` — list child git repos
- `POST /api/apps/local-review-sage/scope` — `{repo, scope, base?}` → diff record + fenced review task
- `POST /api/apps/local-review-sage/review` — `{records:[…]}` → Focus Report + HTML (or `{repo,scope}` → review task)
- `POST /api/apps/local-review-sage/ndjson` — `{findings}` → NDJSON (CodeRabbit `--agent` shape)
- `POST /api/apps/local-review-sage/autofix` — `{findings}` → `{stage_a:[…], stage_b:{…}}`

## Two-stage autofix

- **Stage A** — one self-contained fix prompt per finding: the finding, a
  location anchor, one imperative instruction, and an untrusted-data hardening
  preamble (CodeRabbit shape).
- **Stage B** — a single **coordinated** plan across all Stage-A prompts:
  de-duplicates findings sharing a root cause, orders fixes so they do not
  clobber each other, merges same-file/same-function edits, and flags fix-vs-fix
  conflicts. Output the coordinated plan, not N isolated prompts.

## Security

The app's entire input is untrusted code. Every diff, description, and
finding-derived string that crosses into a review prompt is wrapped in a
sentinel-delimited untrusted-data fence with a hardening preamble, and embedded
sentinels are neutralized (`backend/routes.py: fence_untrusted`). Git is always
invoked through subprocess arg lists — never a shell string — so an untrusted
repo path or branch name cannot inject a command.

## Install

```
kirocrew app install /home/example/repos/personal/kiro-crew-local-review-sage
# then restart the gateway and enable the app
```

`install.sh` runs at the installed path, checks the `git` dependency, and seeds
`data/config.json` with an absolute `parent_folder` (the installer knows `$HOME`;
the browser does not).

## Local configuration and release checks

Keep deployment-specific URLs, tenant identifiers, credentials, and personal paths outside this repository.
Use the app configuration or documented environment settings. Keep local configuration in an ignored file or in the host credential store.
Do not place access tokens or passwords in `app.json`, sample data, tests, screenshots, or generated reports.

Before installation, install the declared dependencies and run the repository tests and manifest validation.
Use Kiro Crew's normal app update command so the host preserves application data and reloads its backend safely.
Keep runtime `data/`, browser profiles, account databases, and generated evidence separate from source code.

The release process publishes reviewed file snapshots with independent distribution history.
Only `latest` and `next` are maintained release branches. Do not mirror development history or private configuration into a distribution repository.
