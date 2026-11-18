---
inclusion: always
---

# Product — kiro-crew-local-review-sage

> Orientation summary. Detail lives in `README.md`, `docs/local-review-sage-overview.md`
> and `docs/local-review-sage-vs-coderabbit.md`.
> Status: **v0.1.1 proof of concept** (from `app.json`). It needs more work before it can be
> deployed and maintained.

## What it is

A Kiro Crew dashboard app named **Local Review Sage**. It reviews code changes in a folder of
**local git repositories**. There is no GitHub, no pull request and no `gh` CLI. It uses a
vendored copy of the Code Review Sage engine (`sage_lib/`), so it does not depend on the
built-in Code Review Sage app.

## Who uses it

- A developer who wants a review before they commit, push or merge, on their own machine.
- A crew-member persona is provided: `crew/local-review-conductor.md`
  ("review my working tree in <path>").

## Major capability areas

- **Three git scopes**, each with its own depth:
  - `working` — uncommitted changes (`git diff HEAD`), light: correctness only.
  - `staged` — local commits not pushed, medium: code dimensions + commit message vs diff.
  - `branch` — whole feature branch vs its base (merge-base), deep: design, blast radius, scope creep.
- **Base detection**: explicit base → upstream → closest merge-base of main/master/develop/trunk
  → reflog "Created from" → else ask the user.
- **Review lenses** (`lenses/*.md`), including a cross-model lens panel (Claude + GPT families).
- **Focus Report** (prioritized findings) and an **NDJSON export** in the CodeRabbit `--agent` shape.
- **Two-stage autofix**: one fix prompt per finding, then one coordinated, de-duplicated plan.
- **Explain**, **commit-message** drafting and **commit** helpers (routes `/explain`,
  `/commit-message`, `/commit`).
- Background **jobs** with stored results, so a reopened tab can show a past run.

## Security stance (from README)

- All repo content is untrusted. Every diff and finding string is fenced before it enters a
  review prompt (`fence_untrusted` in `backend/routes.py`).
- git runs through subprocess argument lists, never a shell string.

## Platform

- `app.json` declares macOS and Linux. `defaultEnabled: false`.
