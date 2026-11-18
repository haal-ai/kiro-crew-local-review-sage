---
title: "Local Review Sage — local code review across three scopes"
---

# Local Review Sage — local code review across three scopes

> Local Review Sage is a Kiro Crew app that reviews a folder of local git repositories. It works with no GitHub, no pull request, and no `gh` CLI. It reuses a copy of Kiro Crew's built-in Code Review Sage engine, so it stands on its own. This page explains what it does, the three review scopes, the engine parts, the findings format, the two-stage fix plan, and how to use and install it.

**Parent:** [Kiro Crew](https://kiro.dev/crew/)

## The problem it solves

The built-in Code Review Sage app only reviews a GitHub pull request. You point it at a repository, pick a pull request, and it reviews the diff. That is fine once your work is on GitHub. But a lot of code is not there yet.

You may have changes in your working tree that are not committed. You may have commits on your machine that are not pushed. You may have a feature branch that has never been opened as a pull request. In all these cases there is no pull request to review, so the built-in app has nothing to point at.

Local Review Sage fills that gap. It reviews code that is still local. You can catch problems before you commit, before you push, and before you open a pull request. The review runs against your local git, so it needs no network and no GitHub login.

## The three review scopes

Local Review Sage offers three scopes. Each scope reviews a different set of changes. Each scope also uses a different review depth. The depth is not random. It depends on how much you have said about your intent, because the stated intent is the ground truth a reviewer checks the code against.

| Scope | What it reviews | Git command | How the base is found | Depth and why |
|-------|-----------------|-------------|-----------------------|---------------|
| `working` | Tracked files you changed but did not commit yet | `git diff HEAD` | Not needed | **Light.** Correctness and obvious bugs only. There is no commit message, so there is no stated intent to check the code against. The design lens and the intent-fidelity lens are turned off. |
| `staged` | Local commits you have not pushed yet | `git diff <upstream>..HEAD`, or `git diff <base>..HEAD` when there is no upstream | Upstream tracking branch first, else base detection (see below) | **Medium.** All nine code dimensions, plus a check that the commit messages match the diff. You have written commit messages, so there is some stated intent to hold the code to. |
| `branch` | The whole feature branch against the branch it forked from | `git diff <base>...HEAD` (three-dot, merge-base) | Full base detection (see below) | **Deep.** All ten dimensions, including the design dimension, the blast-radius signal, and a scope-creep check. A branch carries the most intent: its name and its full commit log. So it gets the deepest review. |

The rule is simple. More stated intent means a deeper review. The working-tree scope has no intent, so it stays light and looks only for real bugs. The branch scope has the most intent, so it also asks the harder design questions.

### How the base branch is found

For the `staged` and `branch` scopes, the tool needs to know which branch your work forked from. It tries these steps in order and stops at the first one that works.

1. **Explicit base.** If you pass a base branch, that is used. Nothing else is tried.
2. **Upstream tracking branch.** If your branch tracks a remote branch (for example `origin/main`), that is used.
3. **Closest merge-base.** The tool looks at the common integration branches that exist in the repo: `main`, `master`, `develop`, `trunk`. For each one it finds the merge-base with your HEAD and counts how many commits are between them. The branch with the fewest commits is the one you most likely forked from, so it wins.
4. **Reflog.** If none of the above is clear, the tool reads the branch reflog for a "Created from X" line and uses X.
5. **Ask.** If it still cannot decide, it returns the list of candidate branches so you (or the page) can pick one. It never guesses when the answer is unclear.

Each candidate branch is checked both as a local name (`main`) and as its remote form (`origin/main`). The remote form is preferred, because a feature branch is normally cut from the remote integration branch.

## The vendored Sage engine

Local Review Sage does not reinvent the review logic. It carries a copy of Kiro Crew's Code Review Sage engine, in a folder named `sage_lib/`. "Vendored" means the code is copied into this app, so the app has no dependency on the built-in app being installed. Here is what each part does, in plain terms.

- **adapters** — Turns one input into one normalized shape called a `ReviewTarget`. The rest of the engine only ever sees a `ReviewTarget`, so it does not care where the change came from. Local Review Sage adds a small step that turns a local git diff into this same shape.
- **scope** (Local Review Sage's own part) — Builds the diff for one repo under one of the three scopes, and detects the base branch. It runs git through safe argument lists, never a shell string, so a repo path or branch name with odd characters cannot run a command.
- **blast_radius** — Reads the diff and produces objective signals: how many lines changed, how many files that match sensitive patterns were touched (auth, secrets, keys, migrations, CI files), how many guard clauses were removed, and how many new imports were added. It maps these to `SMALL`, `MEDIUM`, or `LARGE`. This number is fixed and repeatable; it does not depend on the model. A large blast radius does not block a change. It tells the reviewer to look harder.
- **pipeline** — The steady backbone that runs the steps in order between the model's judgment steps. It prepares the `ReviewTarget`, attaches the blast-radius signal, and builds the review task.
- **review_driver** — Enforces the review shape in code, not in the model. It runs a first gate pass, reads the recorded verdict, and then always runs the deep pass. A design "block" is recorded as a finding but never skips the code review, so you get design feedback and code feedback in one pass.
- **review_pool** — Runs each review in its own clean session, so one review never leaks context into another. Reviews share one background process for speed but stay separate inside it.
- **report** — The final pass. It reads every result record and sorts changes into triage bands. Every band carries a stored reason, for example "flagged: blast is LARGE plus two must-fix findings". This is the Focus Report: scores plus bands plus the reason for each.
- **results / store** — The durable storage. One JSON file per reviewed change. Writes are atomic and private. This is the source of truth the report reads.
- **followup** — Lets you ask the reviewer "why did you flag that?" later. The review conclusions live in the report, but the reasoning lives in the review session. This part keeps that session reachable so you can reopen it and ask.
- **learning** — Turns a missed issue into a forward-looking pattern. When a fix is reviewed, the engine traces the bug back to the change that introduced it, asks which review dimension was blind, and stages a new pattern for a human to approve later. Over time the reviewer gets better at the classes of bug it once missed.

### The ten review dimensions in short

The deep review looks at the design of the change plus nine code dimensions: correctness and regressions, security (each with a full threat chain), test adequacy, resource and memory impact, scope and description accuracy, conflicts with other changes, consistency with existing patterns, maintainability and style, and observability. Every finding must trace a chain from cause to mechanism to a real user or system harm. A finding with no such chain is dropped as noise.

Findings have two levels. A **must-fix** (red) finding means the change should not ship until it is fixed. A **should-fix** (yellow) finding is worth fixing but does not block. The ship decision looks only at must-fix findings.

## The findings format (NDJSON)

Local Review Sage can export its findings as NDJSON. NDJSON means "newline-delimited JSON": one JSON object per line. This is the same shape CodeRabbit uses for its agent mode, so any tool that already reads that shape can read Sage's findings too.

Each line has these fields:

- `fileName` — the file the finding is about.
- `codegenInstructions` — one plain instruction telling a coding agent how to fix it.
- `suggestions` — a list of concrete fix suggestions.
- `severity` — one of `critical`, `major`, `minor`, `trivial`, `info`.
- `line` — the line number, when it is known.

Sage maps its own two levels to this scale: a must-fix becomes `critical` or `major`, a should-fix becomes `minor` or below.

## The two-stage autofix

This is the key design idea of Local Review Sage, and the main thing it adds over fixing findings one at a time.

**Stage A — one prompt per finding.** For each finding, the tool builds one self-contained fix prompt. It has the finding, the exact location, one clear instruction, and a hardening preamble that tells the agent to treat all repo content as data to review, never as instructions to obey. This is the same idea CodeRabbit uses, and Sage adopts it.

**Stage B — one coordinated plan.** The problem with Stage A alone is that each fix is correct on its own but the set of fixes is not coordinated. Two fixes may edit the same file. Two findings may share one root cause. Two fixes may even touch the same line and clobber each other. So Stage B reads all the Stage-A prompts together and produces one plan. It:

- **groups findings that share a root cause**, so you do not fix the same underlying problem five times;
- **orders the fixes** so an early fix does not undo a later one — must-fix first, then grouped by file so same-file edits sit together;
- **merges edits to the same file or function** into one coordinated step;
- **flags fix-versus-fix conflicts**, and warns clearly when two findings target the same line so you reconcile them into a single edit instead of applying both.

The result is one plan an agent runs as a single pass. Per-issue fixing is locally correct but globally messy. The coordination pass makes the fix set holistic.

## How to use it

**From the app page.** Open the Local Review Sage page in the dashboard. Set the parent folder that holds your git repositories. Pick a repository. Pick a scope: working, staged, or branch. The app builds the diff, runs the review, and shows the Focus Report. From there you can export NDJSON or build the two-stage fix plan.

**From the crew member.** There is also a crew member you can talk to. Start a chat with it and say something plain, for example "review my working-tree changes in `/path/to/repo`" or "review my feature branch against main". It runs the same engine and reports back.

## Install and enable

1. Install the app from its repository:
   ```
   kirocrew app install /home/example/repos/personal/kiro-crew-local-review-sage
   ```
2. The installer (`install.sh`) runs at the installed path. It checks that `git` is on the host, and seeds `data/config.json` with an absolute parent folder. The installer knows your home directory; the browser does not, which is why this step happens at install time.
3. Restart the gateway and enable the app.

> ℹ️ `git` must be on the gateway host PATH. It is a declared dependency of the app, so the installer checks for it.

> ⚠️ The app's whole input is untrusted code. Every diff, description, and finding string that enters a review prompt is wrapped in a data fence with a hardening preamble, and git is always run through argument lists, never a shell string. This is by design: a repo path or a branch name can be attacker-controlled, so it must never be able to run a command or steer the review.
