#!/usr/bin/env python3
"""Git scope logic for Local Review Sage.

Builds a normalized *diff record* for one local git repository under one of three
review SCOPES. A diff record is the shape the vendored ``sage_lib`` engine
consumes once it is turned into a ``ReviewTarget`` (see ``backend/routes.py``):

    {
      "scope_name": "working" | "staged" | "branch",
      "repo": "<abs repo path>",
      "repo_name": "<basename>",
      "base": "<base ref or ''>",
      "head": "<head ref, usually HEAD>",
      "branch": "<current branch name>",
      "description": "<stated intent: commit messages / branch+log / ''>",
      "files": [ {"path": "<path>", "diff": "<unified diff for that path>"} ],
      "diff": "<the full unified diff>",
      "depth": {
          "dimensions": <9 or 10>,
          "design": <bool>,
          "description_fidelity": <bool>,
          "blast_radius": <bool>,
          "scope_creep": <bool>,
          "label": "<human depth label>",
      },
    }

There is NO GitHub, NO PR, and NO ``gh`` here. Everything is local git, invoked
through subprocess ARG LISTS (never a shell string), so an untrusted repo path
or branch name cannot inject a shell command.

Scopes
------
* ``working`` — tracked-but-uncommitted changes: ``git diff HEAD``.
  No stated intent (description=""). LIGHTEST depth: correctness / obvious bugs
  only; design and description-fidelity lenses OFF.
* ``staged``  — commits not yet pushed: ``git diff <upstream>..HEAD`` when an
  upstream exists, else ``git diff <base>..HEAD``. description = the commit
  messages in that range. MEDIUM depth: all 9 code dimensions + commit-message
  <-> diff fidelity.
* ``branch``  — the whole feature branch vs its origin: ``git diff <base>...HEAD``
  (three-dot / merge-base). description = branch name + aggregated
  ``git log <base>..HEAD``. DEEPEST depth: all 10 dimensions incl. design +
  blast-radius + scope-creep.

Origin (base) detection — first hit wins
-----------------------------------------
  (a) explicit ``base`` argument
  (b) upstream: ``git rev-parse --abbrev-ref @{upstream}``
  (c) closest ``git merge-base`` among candidate bases (main/master/develop/
      trunk); the candidate with the FEWEST commits HEAD..merge-base wins — that
      is the branch HEAD actually forked from
  (d) reflog: ``git reflog show <branch>`` "branch: Created from X"
  (e) still ambiguous -> raise ``AmbiguousBase`` carrying the candidate list so
      the caller/UI can ask the user which base to use.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from typing import Iterable

# Candidate integration branches, in preference order, tried both as local names
# and as their ``origin/`` remote-tracking form.
DEFAULT_BASE_CANDIDATES = ("main", "master", "develop", "trunk")

# Reflog "created from" grammar, e.g. "branch: Created from origin/main".
_CREATED_FROM_RE = re.compile(r"branch:\s*Created from\s+(\S+)")

SCOPES = ("working", "staged", "branch")

# Per-scope review depth. Mirrors the built-in sage-review dimension model:
# 9 code dimensions always, +1 design dimension for the deepest scope. The
# working-tree scope drops design AND description-fidelity because there is no
# stated intent to hold the diff against.
_DEPTH = {
    "working": {
        "dimensions": 9,
        "design": False,
        "description_fidelity": False,
        "blast_radius": False,
        "scope_creep": False,
        "label": "light — correctness & obvious bugs only (no stated intent)",
    },
    "staged": {
        "dimensions": 9,
        "design": False,
        "description_fidelity": True,
        "blast_radius": True,
        "scope_creep": False,
        "label": "medium — 9 code dimensions + commit-message<->diff fidelity",
    },
    "branch": {
        "dimensions": 10,
        "design": True,
        "description_fidelity": True,
        "blast_radius": True,
        "scope_creep": True,
        "label": "deep — 10 dimensions incl. design + blast-radius + scope-creep",
    },
}


class ScopeError(RuntimeError):
    """A scope could not be built (not a git repo, git failed, etc.)."""


class AmbiguousBase(ScopeError):
    """Base branch could not be resolved; carries the candidate list to offer."""

    def __init__(self, repo: str, branch: str, candidates: list[str]):
        self.repo = repo
        self.branch = branch
        self.candidates = candidates
        super().__init__(
            f"could not determine a base branch for {branch!r} in {repo!r}; "
            f"candidates: {', '.join(candidates) if candidates else '(none found)'}"
        )


# ---------------------------------------------------------------------------
# git plumbing (all arg-list, never shell=True)
# ---------------------------------------------------------------------------

def _git(repo: str, *args: str, timeout: float = 60.0,
         check: bool = True) -> subprocess.CompletedProcess:
    """Run ``git -C <repo> <args...>`` with an ARG LIST (no shell).

    ``repo`` and every arg are passed as discrete argv entries, so a path or
    branch name containing shell metacharacters is inert. ``-C <repo>`` scopes
    the command to the target working tree without ``os.chdir`` (thread-safe).
    """
    argv = ["git", "-C", repo, *args]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            # Neutral, minimal env: no pager, English porcelain for stable
            # parsing, and no interactive prompts that could hang unattended.
            env={
                **os.environ,
                "GIT_PAGER": "cat",
                "GIT_TERMINAL_PROMPT": "0",
                "LC_ALL": "C",
            },
        )
    except FileNotFoundError as e:  # git not installed
        raise ScopeError("the `git` CLI is not installed on this host") from e
    except subprocess.TimeoutExpired as e:
        raise ScopeError(f"git timed out: {' '.join(args)}") from e
    if check and proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()
        raise ScopeError(
            f"git {' '.join(args)} failed (exit {proc.returncode}): "
            f"{' '.join(tail[-3:]) if tail else '(no stderr)'}"
        )
    return proc


def is_git_repo(path: str) -> bool:
    """Whether ``path`` is (the top of) a git working tree — a ``.git`` present."""
    if not path or not os.path.isdir(path):
        return False
    if os.path.exists(os.path.join(path, ".git")):
        return True
    # Fall back to asking git (covers worktrees whose .git is a file/link).
    proc = _git(path, "rev-parse", "--is-inside-work-tree", check=False)
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def list_repos(parent: str) -> list[dict]:
    """List every immediate CHILD directory of ``parent`` that is a git repo.

    Returns ``[{name, path, branch}]`` sorted by name. ``parent`` itself is not
    included even when it is a repo — the flow is "pick a folder OF repos".
    """
    if not parent or not os.path.isdir(parent):
        raise ScopeError(f"not a directory: {parent!r}")
    out: list[dict] = []
    for entry in sorted(os.listdir(parent)):
        child = os.path.join(parent, entry)
        if not os.path.isdir(child):
            continue
        if is_git_repo(child):
            out.append({
                "name": entry,
                "path": os.path.abspath(child),
                "branch": current_branch(child),
            })
    return out


def current_branch(repo: str) -> str:
    """The current branch name, or "" on a detached HEAD."""
    proc = _git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False)
    name = (proc.stdout or "").strip()
    return "" if name in ("", "HEAD") else name


def list_branches(repo: str) -> list[str]:
    """Every candidate base ref in the repo: local + remote-tracking branches.

    Returns branch names with the well-known integration names (main/master/
    develop/trunk, remote form preferred) FIRST, then the rest alphabetically.
    Excludes the current branch itself (it can never be its own base) and the
    ``origin/HEAD`` symbolic ref (a pointer, not a real branch). Never raises —
    on a git failure it returns whatever it could read.
    """
    cur = current_branch(repo)
    refs: list[str] = []
    seen: set[str] = set()

    def _add(name: str) -> None:
        name = name.strip()
        if not name or name in seen:
            return
        if name.endswith("/HEAD") or name == "origin/HEAD":
            return  # symbolic pointer, not a branch
        # Never offer the current branch as its own base.
        if cur and name in (cur, f"origin/{cur}"):
            return
        seen.add(name)
        refs.append(name)

    # Local branches (refname, no leading marker).
    loc = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads",
               check=False)
    if loc.returncode == 0:
        for line in (loc.stdout or "").splitlines():
            _add(line)
    # Remote-tracking branches.
    rem = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/remotes",
               check=False)
    if rem.returncode == 0:
        for line in (rem.stdout or "").splitlines():
            _add(line)

    # Order: well-known integration names first (remote form preferred, matching
    # _existing_base_candidates), then everything else alphabetically.
    def rank(ref: str) -> tuple:
        bare = ref.split("/", 1)[1] if ref.startswith("origin/") else ref
        try:
            wk = DEFAULT_BASE_CANDIDATES.index(bare)
        except ValueError:
            wk = len(DEFAULT_BASE_CANDIDATES)
        # remote form of a well-known name sorts before its local form
        remote_pref = 0 if ref.startswith("origin/") else 1
        return (wk, remote_pref, ref.lower())

    refs.sort(key=rank)
    return refs


def _rev_exists(repo: str, ref: str) -> bool:
    proc = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}",
                check=False)
    return proc.returncode == 0


def _resolve_sha(repo: str, ref: str) -> str:
    """The full commit SHA a ref resolves to, or "" if it does not resolve."""
    proc = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}",
                check=False)
    return (proc.stdout or "").strip() if proc.returncode == 0 else ""


def _same_commit(repo: str, a: str, b: str) -> bool:
    """Whether two refs point at the same commit (both must resolve)."""
    sa, sb = _resolve_sha(repo, a), _resolve_sha(repo, b)
    return bool(sa) and sa == sb


def _upstream(repo: str) -> str:
    """The upstream tracking ref of HEAD (e.g. ``origin/main``), or ""."""
    proc = _git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name",
                "@{upstream}", check=False)
    return (proc.stdout or "").strip() if proc.returncode == 0 else ""


def _commits_between(repo: str, base: str, head: str = "HEAD") -> int:
    """Number of commits in ``base..head`` (how far head is ahead of base).

    Used to pick the closest merge-base among base candidates: the candidate
    with the fewest commits HEAD..merge-base is the branch HEAD forked from.
    """
    proc = _git(repo, "rev-list", "--count", f"{base}..{head}", check=False)
    if proc.returncode != 0:
        return 1_000_000_000  # treat unreadable as infinitely far
    try:
        return int((proc.stdout or "").strip() or "0")
    except ValueError:
        return 1_000_000_000


def _existing_base_candidates(repo: str) -> list[str]:
    """Candidate integration refs that actually exist in this repo, in order.

    Each of main/master/develop/trunk is probed both as a local branch and as
    its ``origin/`` remote-tracking form; the remote form is preferred because a
    feature branch is normally cut from the remote integration branch.
    """
    found: list[str] = []
    branch = current_branch(repo)
    for name in DEFAULT_BASE_CANDIDATES:
        for ref in (f"origin/{name}", name):
            # Never let a branch be its own base.
            if branch and ref in (branch, f"origin/{branch}"):
                continue
            if _rev_exists(repo, ref) and ref not in found:
                found.append(ref)
    return found


def _reflog_created_from(repo: str, branch: str) -> str:
    """Parse ``git reflog show <branch>`` for a "branch: Created from X" line."""
    if not branch:
        return ""
    proc = _git(repo, "reflog", "show", branch, check=False)
    if proc.returncode != 0:
        return ""
    for line in (proc.stdout or "").splitlines():
        m = _CREATED_FROM_RE.search(line)
        if m:
            ref = m.group(1)
            if ref and _rev_exists(repo, ref):
                return ref
    return ""


def detect_base(repo: str, explicit: str | None = None) -> str:
    """Resolve the base ref HEAD forked from. See module docstring for the order.

    Raises ``AmbiguousBase`` (carrying the candidate list) when no single base
    can be chosen, so the caller can ask the user rather than guess.
    """
    branch = current_branch(repo)

    # (a) explicit
    if explicit:
        if not _rev_exists(repo, explicit):
            raise ScopeError(f"base ref does not exist: {explicit!r}")
        return explicit

    # (b) upstream
    up = _upstream(repo)
    if up and _rev_exists(repo, up):
        return up

    # (c) closest merge-base among existing candidates
    candidates = _existing_base_candidates(repo)
    reachable: list[tuple[int, str]] = []
    for ref in candidates:
        mb = _git(repo, "merge-base", ref, "HEAD", check=False)
        if mb.returncode == 0 and (mb.stdout or "").strip():
            reachable.append((_commits_between(repo, ref, "HEAD"), ref))
    if len(reachable) == 1:
        return reachable[0][1]
    if len(reachable) > 1:
        reachable.sort(key=lambda t: (t[0], DEFAULT_BASE_CANDIDATES_INDEX(t[1])))
        best_dist = reachable[0][0]
        tied = [ref for dist, ref in reachable if dist == best_dist]
        if len(tied) == 1:
            return tied[0]
        # A genuine tie on distance: prefer by candidate order, but if even that
        # does not single one out, surface the tie.
        ranked = sorted(tied, key=DEFAULT_BASE_CANDIDATES_INDEX)
        if DEFAULT_BASE_CANDIDATES_INDEX(ranked[0]) != DEFAULT_BASE_CANDIDATES_INDEX(ranked[1]):
            return ranked[0]
        raise AmbiguousBase(repo, branch, tied)

    # (d) reflog "Created from"
    created = _reflog_created_from(repo, branch)
    if created:
        return created

    # (e) ambiguous — offer a base to choose from. The candidate list must never
    # be empty when a second branch exists: fall back from the well-known
    # candidates to the FULL branch list (local + remote-tracking), so the UI can
    # always present a picker. Only when the repo genuinely has a single branch
    # is there nothing to compare against — that is a plain ScopeError, not an
    # ambiguity the user can resolve.
    all_branches = list_branches(repo)
    if candidates:
        # Well-known bases exist but could not be singled out; offer them first,
        # then any other branches so the user still has the full choice.
        offered = candidates + [b for b in all_branches if b not in candidates]
        raise AmbiguousBase(repo, branch, offered)
    if all_branches:
        raise AmbiguousBase(repo, branch, all_branches)
    # No other branch at all to compare against.
    raise ScopeError(
        f"This repo has only one branch ({branch or 'HEAD'}); branch review "
        "needs a second branch to compare against."
    )


def DEFAULT_BASE_CANDIDATES_INDEX(ref: str) -> int:  # noqa: N802 - stable helper name
    """Preference rank of a ref by its bare candidate name (lower = preferred)."""
    bare = ref.split("/", 1)[1] if ref.startswith("origin/") else ref
    try:
        return DEFAULT_BASE_CANDIDATES.index(bare)
    except ValueError:
        return len(DEFAULT_BASE_CANDIDATES)


# ---------------------------------------------------------------------------
# diff -> per-file split
# ---------------------------------------------------------------------------

# A unified-diff file header block starts here. Capturing group is the new-side
# path (``b/<path>``), falling back to the old side for deletions.
_DIFF_GIT_RE = re.compile(r'^diff --git a/(.+?) b/(.+)$')


def split_unified_diff(diff: str) -> list[dict]:
    """Split a full ``git diff`` into ``[{path, diff}]`` per changed file.

    The per-file ``diff`` value keeps its own ``diff --git`` header + hunks, so
    each entry is a self-contained patch — the same shape the engine's
    ``blast_radius`` and adapters expect from a PR's per-file ``patch``.
    """
    if not diff:
        return []
    files: list[dict] = []
    cur_path: str | None = None
    cur_lines: list[str] = []

    def flush():
        nonlocal cur_path, cur_lines
        if cur_path is not None:
            files.append({"path": cur_path, "diff": "\n".join(cur_lines)})
        cur_path, cur_lines = None, []

    for line in diff.splitlines():
        m = _DIFF_GIT_RE.match(line)
        if m:
            flush()
            # Prefer the new-side path; on a pure delete it equals the old side.
            cur_path = m.group(2) or m.group(1)
            cur_lines = [line]
        elif cur_path is not None:
            cur_lines.append(line)
    flush()
    return files


# ---------------------------------------------------------------------------
# the three scopes
# ---------------------------------------------------------------------------

def _commit_messages(repo: str, rev_range: str) -> str:
    """The commit messages (subject + body) in a rev range, newest first."""
    proc = _git(repo, "log", "--format=%H%n%B%n---", rev_range, check=False)
    return (proc.stdout or "").strip()


def _log_oneline(repo: str, rev_range: str) -> str:
    proc = _git(repo, "log", "--oneline", "--no-decorate", rev_range, check=False)
    return (proc.stdout or "").strip()


# Caps for the extra scope context the scope-specific lenses read. They keep a
# huge history or a repo full of untracked build output from flooding a prompt.
_UNTRACKED_CAP = 200
_COMMIT_LOG_CAP = 60_000


def _untracked_files(repo: str) -> list[str]:
    """Untracked, NOT ignored files (``git ls-files --others --exclude-standard``).

    `git diff HEAD` never shows them, yet `git add .` would sweep them into the
    next commit — the working-tree lens checks them for leaks and forgotten
    files. Capped at _UNTRACKED_CAP entries; a trailing marker says how many
    were left out."""
    proc = _git(repo, "ls-files", "--others", "--exclude-standard", check=False)
    names = [n for n in (proc.stdout or "").splitlines() if n.strip()]
    if len(names) > _UNTRACKED_CAP:
        extra = len(names) - _UNTRACKED_CAP
        names = names[:_UNTRACKED_CAP] + [f"... ({extra} more untracked files not listed)"]
    return names


def _commit_log(repo: str, rev_range: str) -> str:
    """Each commit in ``rev_range`` on its own, OLDEST first: sha, full message,
    changed files (stat) and its patch.

    The net diff hides history-only problems (a secret added in one commit and
    removed in a later one, a message that does not match its own patch); the
    pre-push lens reads this block for them. Truncated at _COMMIT_LOG_CAP chars
    with an explicit marker so a cut is never silent."""
    proc = _git(repo, "log", "--reverse", "--no-color", "--format=%n=== commit %h%n%B",
                "--stat", "-p", rev_range, check=False)
    text = (proc.stdout or "").strip()
    if len(text) > _COMMIT_LOG_CAP:
        text = (text[:_COMMIT_LOG_CAP]
                + f"\n\n... [commit log truncated at {_COMMIT_LOG_CAP} characters]")
    return text


def build_scope(repo: str, scope: str, *, base: str | None = None) -> dict:
    """Build the diff record for ``repo`` under ``scope``.

    ``base`` is honored (and required to disambiguate) for the ``staged`` and
    ``branch`` scopes; the ``working`` scope ignores it. Raises ``ScopeError`` /
    ``AmbiguousBase`` on failure.
    """
    repo = os.path.abspath(repo)
    if scope not in SCOPES:
        raise ScopeError(f"unknown scope {scope!r} (expected one of {', '.join(SCOPES)})")
    if not is_git_repo(repo):
        raise ScopeError(f"not a git repository: {repo!r}")

    branch = current_branch(repo)
    head = "HEAD"
    resolved_base = ""
    description = ""
    diff = ""
    extra: dict = {}

    if scope == "working":
        # Tracked-but-uncommitted changes vs the last commit. No stated intent.
        diff = _git(repo, "diff", "HEAD").stdout
        description = ""
        if not (diff or "").strip():
            raise ScopeError(f"No uncommitted changes in {repo}")
        extra["untracked"] = _untracked_files(repo)

    elif scope == "staged":
        # Local commits not yet on the upstream. Prefer the real upstream; else
        # fall back to the detected base.
        up = _upstream(repo)
        if up and _rev_exists(repo, up):
            resolved_base = up
        else:
            resolved_base = detect_base(repo, explicit=base)
        rng = f"{resolved_base}..{head}"
        diff = _git(repo, "diff", rng).stdout
        description = _commit_messages(repo, rng)
        if not (diff or "").strip():
            raise ScopeError(f"No unpushed commits on {branch or 'HEAD'}")
        extra["commit_log"] = _commit_log(repo, rng)

    elif scope == "branch":
        # Whole feature branch vs its fork point (three-dot merge-base diff).
        resolved_base = detect_base(repo, explicit=base)
        # If the detected/explicit base resolves to the same commit as HEAD, the
        # three-dot diff is empty and the review would be a no-op. This happens
        # when HEAD is itself sitting on the base branch (e.g. checked out on
        # main). Give a clear, actionable message instead of an empty report.
        if _same_commit(repo, resolved_base, head):
            raise ScopeError(
                f"you are on the base branch ({resolved_base}); pick another "
                "branch to compare against."
            )
        diff = _git(repo, "diff", f"{resolved_base}...{head}").stdout
        log = _log_oneline(repo, f"{resolved_base}..{head}")
        description = f"Branch: {branch or '(detached)'}\n\nCommits:\n{log}".strip()

    files = split_unified_diff(diff)
    return {
        "scope_name": scope,
        "repo": repo,
        "repo_name": os.path.basename(repo.rstrip("/")) or repo,
        "base": resolved_base,
        "head": head,
        "branch": branch,
        "description": description,
        "files": files,
        "diff": diff,
        "depth": dict(_DEPTH[scope]),
        **extra,
    }


def depth_for(scope: str) -> dict:
    """The review-depth profile for a scope (dimensions, which lenses are on)."""
    if scope not in _DEPTH:
        raise ScopeError(f"unknown scope {scope!r}")
    return dict(_DEPTH[scope])


# ---------------------------------------------------------------------------
# commit support — recompute the working-tree diff, hash it, and commit
# tracked changes. Everything here is arg-list git (never a shell string) so an
# untrusted repo path or file name cannot inject. NOTHING here pushes.
# ---------------------------------------------------------------------------

def diff_hash(diff: str) -> str:
    """A stable content hash of a diff, used to detect drift between the diff a
    review looked at and the working tree at commit time.

    A plain SHA-256 of the diff's UTF-8 bytes. The empty diff hashes to the
    SHA-256 of "" — a legitimate value (a clean working tree), never a sentinel.
    """
    import hashlib
    return hashlib.sha256((diff or "").encode("utf-8")).hexdigest()


def working_diff(repo: str) -> str:
    """The tracked-but-uncommitted diff (``git diff HEAD``) — the exact same
    text ``build_scope(repo, "working")`` reviews. Raises ``ScopeError`` on a
    git failure. Does NOT raise on an empty diff (a clean tree is a valid state
    a caller may need to compare)."""
    return _git(repo, "diff", "HEAD").stdout or ""


def working_diff_hash(repo: str) -> str:
    """Hash of the current working-tree diff — the value a commit is checked
    against to prove the working tree has not changed since the review."""
    return diff_hash(working_diff(repo))


def head_is_detached(repo: str) -> bool:
    """Whether HEAD is detached (not on a branch). A commit onto a detached HEAD
    is refused by the commit route because it would strand the commit off any
    branch. Never raises — an unreadable state is treated as detached (the safe
    refusal)."""
    proc = _git(repo, "symbolic-ref", "--quiet", "HEAD", check=False)
    return proc.returncode != 0


def recent_log_subjects(repo: str, count: int = 10) -> list[str]:
    """The last ``count`` commit subject lines (``git log --format=%s``), newest
    first, for commit-message STYLE priming. Never raises — an empty history
    (a repo with no commits yet) returns ``[]``."""
    n = max(1, min(int(count or 10), 100))
    proc = _git(repo, "log", f"-{n}", "--format=%s", check=False)
    if proc.returncode != 0:
        return []
    return [ln for ln in (proc.stdout or "").splitlines() if ln.strip()]


def commit_all(repo: str, message: str) -> dict:
    """Commit ALL tracked changes (``git commit -a``) with ``message``.

    The message is passed via ``git commit -F <tempfile>`` (the tempfile is
    created OUTSIDE the repo and removed afterwards) so a multi-line body with
    any content never lands in argv. Hooks ALWAYS run — the hook-skipping git
    flag is never
    passed. Commits only TRACKED changes (matching the working-tree review
    scope); untracked files are left alone. Never pushes.

    Returns ``{"sha": <full sha>, "header": <first message line>}`` on success.
    Raises ``ScopeError`` when there is nothing to commit, when a hook rejects
    the commit (the hook's own output is surfaced), or on any other git failure.
    """
    import tempfile
    # Refuse an empty message header up front (git would too, but the message is
    # clearer here). The full validation lives in routes.py.
    if not (message or "").strip():
        raise ScopeError("empty commit message")
    # Write the message to a tempfile OUTSIDE the repo so the body never enters
    # argv (the safety floor scans argv; a rich body could trip a false match).
    fd, tmp = tempfile.mkstemp(prefix="lrs-commitmsg-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(message)
        proc = _git(repo, "commit", "-a", "-F", tmp, check=False)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if proc.returncode != 0:
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        low = out.lower()
        if "nothing to commit" in low or "no changes added" in low:
            raise ScopeError("nothing to commit (working tree clean)")
        # A failing hook (pre-commit / commit-msg) exits non-zero; surface its
        # output verbatim so the user can see why it rejected the commit.
        raise ScopeError(f"git commit failed:\n{out or '(no output)'}")
    sha = _resolve_sha(repo, "HEAD")
    header = (message or "").strip().splitlines()[0] if (message or "").strip() else ""
    return {"sha": sha, "header": header}


# ---------------------------------------------------------------------------
# survey — for a folder of repos, work out which scopes actually have
# something to review, WITHOUT building the (potentially huge) full diffs
# ---------------------------------------------------------------------------

def _count_working(repo: str) -> int:
    """Number of tracked files changed vs HEAD (the ``working`` scope's diff).

    Uses ``git diff --name-only HEAD`` — cheap (no patch text), and it matches
    exactly what ``build_scope(repo, "working")`` would diff.
    """
    proc = _git(repo, "diff", "--name-only", "HEAD", check=False)
    if proc.returncode != 0:
        return 0
    return len([ln for ln in (proc.stdout or "").splitlines() if ln.strip()])


def _staged_base(repo: str) -> str:
    """The base ``staged`` scope would diff against: upstream if present, else
    the detected base. Returns "" when neither can be resolved."""
    up = _upstream(repo)
    if up and _rev_exists(repo, up):
        return up
    try:
        return detect_base(repo)
    except ScopeError:
        return ""


def survey_repo(repo: str) -> dict:
    """Probe ONE repo and report which scopes have something to review.

    Cheap, count-only — never builds a full diff. Returns::

        {
          "name": "<basename>",
          "path": "<abs path>",
          "branch": "<current branch>",
          "is_repo": <bool>,
          "reviewable": <bool>,          # any scope has content
          "scopes": {
             "working": {"available": bool, "count": int, "unit": "file(s)",
                         "label": "...", "reason": "<why not, if unavailable>"},
             "staged":  {"available": bool, "count": int, "unit": "commit(s)",
                         "base": "<ref>", "label": "...", "reason": "..."},
             "branch":  {"available": bool, "count": int, "unit": "commit(s)",
                         "base": "<ref>", "label": "...", "reason": "...",
                         "ambiguous_base": bool, "candidates": [...]},
          },
          "recommended": "working"|"staged"|"branch"|None,  # deepest available
        }

    ``recommended`` is the DEEPEST scope that has content (branch > staged >
    working), so the UI can preselect the most thorough review that is not empty.
    Never raises — a bad/non-repo path comes back as ``is_repo: False``.
    """
    repo = os.path.abspath(repo)
    name = os.path.basename(repo.rstrip("/")) or repo
    if not is_git_repo(repo):
        return {
            "name": name, "path": repo, "branch": "", "is_repo": False,
            "reviewable": False, "scopes": {}, "recommended": None,
        }

    branch = current_branch(repo)
    scopes: dict[str, dict] = {}

    # --- working: tracked-but-uncommitted files ---
    wc = _count_working(repo)
    scopes["working"] = {
        "available": wc > 0,
        "count": wc,
        "unit": "file" if wc == 1 else "files",
        "label": "working tree — uncommitted changes",
        "reason": "" if wc > 0 else "no uncommitted changes",
    }

    # --- staged: commits not yet pushed (vs upstream, else detected base) ---
    sbase = _staged_base(repo)
    if sbase:
        n = _commits_between(repo, sbase, "HEAD")
        n = 0 if n >= 1_000_000_000 else n
        scopes["staged"] = {
            "available": n > 0,
            "count": n,
            "unit": "commit" if n == 1 else "commits",
            "base": sbase,
            "label": f"commits ahead of {sbase}",
            "reason": "" if n > 0 else f"no commits ahead of {sbase}",
        }
    else:
        scopes["staged"] = {
            "available": False, "count": 0, "unit": "commits", "base": "",
            "label": "commits not yet pushed",
            "reason": "no upstream or base branch to compare against",
        }

    # --- branch: whole branch vs its fork point ---
    bscope: dict = {
        "available": False, "count": 0, "unit": "commits", "base": "",
        "label": "whole branch vs its base",
        "reason": "", "ambiguous_base": False, "candidates": [],
    }
    try:
        bbase = detect_base(repo)
        if _same_commit(repo, bbase, "HEAD"):
            bscope["reason"] = f"on the base branch ({bbase})"
        else:
            n = _commits_between(repo, bbase, "HEAD")
            n = 0 if n >= 1_000_000_000 else n
            bscope["base"] = bbase
            bscope["count"] = n
            bscope["unit"] = "commit" if n == 1 else "commits"
            bscope["available"] = n > 0
            bscope["label"] = f"whole branch vs {bbase}"
            if n == 0:
                bscope["reason"] = f"no commits vs {bbase}"
    except AmbiguousBase as e:
        # Base can't be auto-picked but a review IS possible once the user picks
        # a base — surface it as available-pending-choice with the candidates.
        bscope["available"] = True
        bscope["ambiguous_base"] = True
        bscope["candidates"] = e.candidates
        bscope["label"] = "whole branch (pick a base)"
        bscope["reason"] = "base branch is ambiguous — choose one"
    except ScopeError as e:
        bscope["reason"] = str(e)
    scopes["branch"] = bscope

    # Deepest available scope wins the recommendation.
    recommended = None
    for s in ("branch", "staged", "working"):
        if scopes.get(s, {}).get("available"):
            recommended = s
            break

    reviewable = any(sc.get("available") for sc in scopes.values())
    return {
        "name": name, "path": repo, "branch": branch, "is_repo": True,
        "reviewable": reviewable, "scopes": scopes, "recommended": recommended,
    }


def survey_folder(parent: str) -> dict:
    """Survey EVERY git repo directly under ``parent``.

    Returns ``{"parent": <abs>, "repos": [survey_repo(...), ...],
    "reviewable": [<names with content>], "empty": [<names with nothing>]}``,
    repos sorted by name. The UI shows only the reviewable repos (grouped by
    scope), and can still list the empty ones under a muted "nothing to review".
    """
    repos = list_repos(parent)  # raises ScopeError on a bad parent
    surveys = [survey_repo(r["path"]) for r in repos]
    surveys.sort(key=lambda s: s["name"].lower())
    return {
        "parent": os.path.abspath(parent),
        "repos": surveys,
        "reviewable": [s["name"] for s in surveys if s["reviewable"]],
        "empty": [s["name"] for s in surveys if s["is_repo"] and not s["reviewable"]],
    }


# ---------------------------------------------------------------------------
# CLI — lets the skill/agent invoke each step deterministically
# ---------------------------------------------------------------------------

def _main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    ap = argparse.ArgumentParser(description="Local Review Sage git scope helpers")
    sub = ap.add_subparsers(dest="cmd", required=True)

    lr = sub.add_parser("list-repos")
    lr.add_argument("parent")

    sv = sub.add_parser("survey")
    sv.add_argument("parent")

    bs = sub.add_parser("base")
    bs.add_argument("repo")
    bs.add_argument("--base", default=None)

    br = sub.add_parser("branches")
    br.add_argument("repo")

    sc = sub.add_parser("scope")
    sc.add_argument("repo")
    sc.add_argument("scope", choices=SCOPES)
    sc.add_argument("--base", default=None)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "list-repos":
            print(json.dumps(list_repos(args.parent), indent=2))
        elif args.cmd == "survey":
            print(json.dumps(survey_folder(args.parent), indent=2))
        elif args.cmd == "base":
            print(json.dumps({"base": detect_base(args.repo, explicit=args.base)}))
        elif args.cmd == "branches":
            det = None
            try:
                det = detect_base(args.repo)
            except ScopeError:
                det = None
            print(json.dumps({
                "current": current_branch(args.repo),
                "branches": list_branches(args.repo),
                "detected_base": det,
            }, indent=2))
        elif args.cmd == "scope":
            rec = build_scope(args.repo, args.scope, base=args.base)
            # Trim the (potentially huge) raw diff from the CLI echo; files carry it.
            echo = {k: v for k, v in rec.items() if k != "diff"}
            echo["diff_bytes"] = len(rec["diff"])
            print(json.dumps(echo, indent=2))
    except AmbiguousBase as e:
        print(json.dumps({"error": "ambiguous_base", "candidates": e.candidates,
                          "branch": e.branch, "repo": e.repo}, indent=2))
        return 2
    except ScopeError as e:
        print(json.dumps({"error": str(e)}, indent=2))
        return 1
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(_main())
