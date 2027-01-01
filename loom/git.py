"""Git queries. Standard library only. Callers run these before taking the session lock."""

import hashlib
import os
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_LIST_UNTRACKED = ("ls-files", "-o", "--exclude-standard", "-z")


_deadline: float | None = None


@contextmanager
def budget(seconds: float) -> Iterator[None]:
    """One shared deadline for the git work inside the block, for hooks whose client is killed at 1.5 s.
    A call past it answers like a failed one. Without a budget each call gets 5 s."""
    global _deadline
    outer, _deadline = _deadline, time.monotonic() + seconds
    try:
        yield
    finally:
        _deadline = outer


def out_of_time() -> bool:
    return _deadline is not None and time.monotonic() >= _deadline


def _run(cwd: str, *args: str) -> subprocess.CompletedProcess | None:
    if out_of_time():
        return None
    timeout = 5 if _deadline is None else _deadline - time.monotonic()
    # Without --no-optional-locks, `status` takes index.lock and can fail an agent's concurrent commit.
    argv = ["git", "--no-optional-locks", "-C", cwd, *args]
    try:
        return subprocess.run(argv, capture_output=True, timeout=timeout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _git(cwd: str, *args: str) -> bytes | None:
    r = _run(cwd, *args)
    return r.stdout if r and r.returncode == 0 else None


def _line(out: bytes | None) -> str | None:
    return os.fsdecode(out).removesuffix("\n") if out else None


def _z(out: bytes | None) -> list[str]:
    return [os.fsdecode(p) for p in (out or b"").split(b"\0") if p]


def _existing_dir(path: str) -> str | None:
    p = path if os.path.isdir(path) else os.path.dirname(path)
    while p and not os.path.isdir(p):
        p = os.path.dirname(p)
    return p or None


def toplevel(path: str) -> str | None:
    d = _existing_dir(path)
    return _line(_git(d, "rev-parse", "--show-toplevel")) if d else None


def common_dir(top: str) -> str | None:
    return _line(_git(top, "rev-parse", "--path-format=absolute", "--git-common-dir"))


def same_repo(top: str, repo_root: str) -> bool:
    """True when `top` is `repo_root` or another worktree of the same repo."""
    if top == repo_root:
        return True
    common = common_dir(top)
    return common is not None and common == common_dir(repo_root)


def head(root: str) -> str | None:
    return _line(_git(root, "rev-parse", "--verify", "-q", "HEAD"))


def head_at(worktree: str, time_ms: int) -> str | None:
    """HEAD of `worktree` at that time, from its reflog. None when there is no reflog to read."""
    # A time before the first entry gives the commit the reflog starts from, which for a worktree added
    # later is the commit it started on. Git trusts entry dates, so a backdated commit can be picked.
    return _line(_git(worktree, "rev-parse", "--verify", "-q", f"HEAD@{{{time_ms // 1000}}}"))


def tracked_files(root: str) -> list[str]:
    return _z(_git(root, "ls-files", "-z"))


def untracked(root: str) -> list[str]:
    return _z(_git(root, *_LIST_UNTRACKED))


def _content_hash(path: str) -> bytes:
    try:
        if os.path.islink(path):
            return hashlib.sha256(os.fsencode(os.readlink(path))).digest()
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").digest()
    except OSError:
        return b"<unreadable>"


def tree_digest(root: str) -> str | None:
    """None when git fails, so that an unread tree never compares equal to a tested one."""
    base = head(root)
    # User-configured diff drivers and textconv filters can hide a real content change.
    diff = _git(root, "diff", base or EMPTY_TREE, "--binary", "--no-ext-diff", "--no-textconv")
    listing = _git(root, *_LIST_UNTRACKED)
    if diff is None or listing is None:
        return None
    h = hashlib.sha256()
    h.update((base or "no-head").encode() + b"\0")
    h.update(diff + b"\0")
    for rel in sorted(_z(listing)):
        # ponytail: checked between files, so one huge untracked file can still overrun a hook's budget.
        if out_of_time():
            return None
        h.update(os.fsencode(rel) + b"\0")
        h.update(_content_hash(os.path.join(root, rel)))
    return h.hexdigest()


def changed_files(worktree: str, base: str | None) -> list[str]:
    """Uncommitted changes, plus commits since `base` when it is given."""
    # -uall: a collapsed "dir/" entry would match no file glob.
    # --no-renames: a move also changes its source path, which may belong to another agent.
    status = _git(worktree, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
    paths = {entry[3:] for entry in _z(status)}
    if base:
        # From the merge base: commits the agent dropped or left behind since `base` are not its changes.
        paths.update(_z(_git(worktree, "diff", "--name-only", "--no-renames", "-z", f"{base}...HEAD")))
    return sorted(paths)


def is_dirty(worktree: str) -> bool:
    return bool(_git(worktree, "status", "--porcelain"))


def reachable(root: str, worktree: str) -> bool | None:
    worktree_head = head(worktree)
    if not worktree_head or not head(root):
        return None
    r = _run(root, "merge-base", "--is-ancestor", worktree_head, "HEAD")
    return {0: True, 1: False}.get(r.returncode) if r else None
