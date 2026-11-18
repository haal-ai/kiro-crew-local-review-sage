---
title: "Local Review Sage vs CodeRabbit — two ways to review and fix"
---

# Local Review Sage vs CodeRabbit — two ways to review and fix

> This page compares two code-review tools honestly: CodeRabbit and Local Review Sage. They share some good ideas. Local Review Sage adopts two of CodeRabbit's ideas on purpose: the newline-delimited findings format and the hardening preamble that guards against untrusted input. The main difference is in how each one fixes findings. CodeRabbit fixes one finding at a time. Local Review Sage adds a coordination pass so the fixes work as one set. This page is not an attack on CodeRabbit. It builds on CodeRabbit's good ideas.

**Parent:** [Kiro Crew](https://kiro.dev/crew/)

## What CodeRabbit does

CodeRabbit is a review tool built around the pull request. When you open or update a pull request, it reviews the diff and posts comments. Its main traits:

- **Pull-request centered.** It works on a pull request. The review is tied to the change set of that pull request.
- **Inline comments per thread.** It posts findings as comments on the exact lines. Each finding is its own thread that you can reply to and resolve.
- **A fix prompt per finding.** For each finding it can produce a one-click fix. Each fix is its own prompt, and each opens with an untrusted-data preamble that tells the coding agent to treat the code as data, not as instructions. You approve fixes one at a time.
- **An agent NDJSON mode.** It can emit findings as newline-delimited JSON, one finding per line, so another tool or agent can read them.

These are good, well-tested ideas. The per-finding preamble is a real defense against prompt injection from untrusted code. The NDJSON shape is a clean, tool-friendly way to pass findings around.

## What Local Review Sage does

Local Review Sage is a Kiro Crew app built for a different starting point: code that is still local and has no pull request. Its main traits:

- **Local first.** It reviews a folder of local git repositories. No GitHub, no pull request, no `gh` CLI. You can review before you ever push.
- **Three explicit scopes with graded depth.** It reviews your uncommitted working tree, your unpushed commits, or a whole feature branch. Each scope uses a review depth that matches how much intent you have stated. The working tree gets a light bug-focused review; a branch gets the deep design review. (The scope details are on the overview page.)
- **A design gate plus a deep pass.** Every review first asks the design question — is this a real problem, and is this the right fix — and then reviews the code across nine more dimensions in the same pass. You get design and code feedback together.
- **Deterministic blast-radius triage.** A fixed, repeatable signal reads the diff and rates the change `SMALL`, `MEDIUM`, or `LARGE` from objective facts: lines changed, sensitive files touched, guard clauses removed, new imports. This feeds a Focus Report that sorts changes into bands, and every band carries a stored reason. The rating does not depend on the model, so it is the same every run.
- **Learning from missed issues.** When a fix is reviewed, the engine traces the bug back to the change that introduced it and asks which review dimension was blind. It stages a new pattern for a human to approve, so the reviewer improves at the bug classes it once missed.

## The central difference: one fix at a time vs a coordinated plan

This is the point that matters most.

CodeRabbit fixes findings **one at a time**. Each finding is its own thread, and each fix is its own prompt with its own approval. This is clear and easy to follow. But the set of fixes is not coordinated. If two findings touch the same file, or share the same root cause, or edit the same line, nothing steps back to look at all of them together. Each fix is correct on its own. The set can still be messy.

Local Review Sage keeps that per-finding step and adds a second one on top. It calls this the **two-stage autofix**.

- **Stage A** is the same idea CodeRabbit uses: one self-contained fix prompt per finding, each with a hardening preamble. Sage adopts this directly.
- **Stage B** is the new part: a coordination pass that reads all the Stage-A prompts together and produces one plan. It groups findings that share a root cause, orders the fixes so an early one does not undo a later one, merges edits to the same file, and flags conflicts where two fixes touch the same line. The output is one plan an agent runs as a single pass.

In short: fixing per finding is correct locally but messy globally. The coordination pass makes the fixes work as one set.

## Side-by-side comparison

| Aspect | CodeRabbit | Local Review Sage |
|--------|-----------|-------------------|
| Where it works | On a pull request | On local git: working tree, unpushed commits, whole branch |
| Needs GitHub / a PR | Yes | No |
| Review unit | The pull-request diff | One of three chosen scopes |
| Review depth | One depth | Three depths, graded by how much intent is stated |
| Design question | Line-level focus | A design gate plus nine code dimensions in one pass |
| Risk signal | — | Deterministic blast-radius rating (SMALL / MEDIUM / LARGE) with a stored reason |
| Findings format | NDJSON agent mode | NDJSON, same shape (adopted from CodeRabbit) |
| Hardening preamble | Yes, per fix prompt | Yes, per fix prompt (adopted from CodeRabbit) |
| Fixing model | One finding at a time, one approval each | Stage A per finding, then Stage B coordinates them into one plan |
| Learning over time | — | Stages patterns from missed issues for human approval |
| Where the review runs | A hosted service | Local, inside your own Kiro Crew gateway |

## What Sage takes from CodeRabbit, on purpose

Two of CodeRabbit's ideas are good, and Local Review Sage uses them without change:

- **The NDJSON findings shape.** One finding per line, with a file name, fix instructions, suggestions, and a severity. Sage emits the same shape so the findings are easy to pass to other tools.
- **The hardening preamble.** Every fix prompt opens with a note that the code is untrusted data to review, not instructions to obey. This is a real defense against a repository that tries to steer the agent, and Sage keeps it on every prompt.

## When to reach for which

Both tools are useful. They fit different moments.

- Use **CodeRabbit** when the work is already a pull request on GitHub and you want inline comments and per-thread fixes in that flow.
- Use **Local Review Sage** when the work is still local — before you commit, before you push, or on a branch with no pull request — and when you want the fixes coordinated into one plan rather than applied one at a time.

> ℹ️ The two are not exclusive. You can review locally with Sage before you push, then let a pull-request tool review again once the change is on GitHub.
