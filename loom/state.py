"""Session state for loom. Standard library only: hooks/client.py imports this under `python3 -I` with no venv."""

import errno
import fcntl
import json
import os
import re
import shutil
import tempfile
import time
import tomllib
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

VERSION = 1
_AGENT_ID = re.compile(r"[A-Za-z0-9_@-][A-Za-z0-9_@.-]{0,199}")
_ERROR_NOTICE = ("loom: a loom hook failed this session, so some checks may be missing. "
                 "`loom status` shows the error count.")


class LockTimeout(Exception):
    pass


class UnknownVersion(Exception):
    pass


def state_root() -> Path:
    return Path(os.environ.get("LOOM_STATE", "~/.local/state/loom")).expanduser()


def _private_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    os.chmod(p, 0o700)  # mkdir's mode is masked by umask and skipped for existing directories
    return p


def session_dir(session_id: str) -> Path:
    if str(uuid.UUID(session_id)) != session_id:
        raise ValueError("session id is not a canonical UUID")
    _private_dir(state_root())
    _private_dir(state_root() / "sessions")
    return _private_dir(state_root() / "sessions" / session_id)


def check_agent_id(agent_id: str) -> str:
    if not _AGENT_ID.fullmatch(agent_id or ""):
        raise ValueError("agent id has characters a file name cannot carry")
    return agent_id


def empty_doc() -> dict:
    return {"v": VERSION, "agents": {}, "pending": {}, "waves": [], "override": None, "tests": [],
            "warnings": [], "coding_stopped": False, "gate_off_noticed": False, "gate_root": None}


def _atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _load(path: Path, session_id: str, set_aside: bool = False) -> dict:
    """set_aside renames an unusable file out of the way. Only the lock holder may pass it: it is about to
    save over the file, while an unlocked reader could rename away a good file a writer has just put there."""
    try:
        doc = json.loads(path.read_text())
    except FileNotFoundError:
        return empty_doc()
    except (OSError, ValueError) as e:
        error = e
    else:
        if isinstance(doc, dict) and doc.get("v") == VERSION:
            return {**empty_doc(), **doc}
        error = UnknownVersion()
    log_error(error, "load", session_id)
    if set_aside:
        os.replace(path, path.with_name(f"{path.name}.bad-{time.time_ns() // 1_000_000}"))
    return empty_doc()


def read(session_id: str) -> dict:
    return _load(session_dir(session_id) / "state.json", session_id)


@contextmanager
def locked(session_id: str, timeout: float = 1.0) -> Iterator[dict]:
    d = session_dir(session_id)
    with open(d / "lock", "a") as lf:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as e:
                if e.errno not in (errno.EAGAIN, errno.EACCES) or time.monotonic() >= deadline:
                    raise LockTimeout() from None
                time.sleep(0.01)
        try:
            doc = _load(d / "state.json", session_id, set_aside=True)
            yield doc
            _atomic_write(d / "state.json", json.dumps(doc))
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def new_agent(*, agent_id: str, parent_agent_id: str | None, label: str, coding: bool, globs: list[str],
              inherited: bool, exports: list[str], reads: list[str], board: bool, result_file: str | None,
              started_ms: int, wave: int | None, repo_root: str | None, base_head: str | None,
              is_teammate: bool, cursor: int) -> dict:
    return {
        "v": VERSION, "agent_id": agent_id, "parent_agent_id": parent_agent_id, "label": label,
        "state": "running", "coding": coding, "globs": globs, "inherited": inherited, "exports": exports,
        "reads": reads, "board": board, "result_file": result_file, "started_ms": started_ms, "wave": wave,
        "repo_root": repo_root, "blocks": 0, "stop_allowed": False, "handback_denied": False,
        "worktree": None, "worktree_base": None, "base_head": base_head, "strays": [], "cursor": cursor,
        "is_teammate": is_teammate,
    }


def running(doc: dict) -> list[dict]:
    return [r for r in doc["agents"].values() if r.get("state") == "running"]


def result_file_state(rec: dict) -> str | None:
    """None if the brief named no file, else "ok", "missing", "empty" or "stale" (not written since start)."""
    if not rec.get("result_file"):
        return None
    try:
        st = os.stat(rec["result_file"])
    except FileNotFoundError:
        return "missing"
    if st.st_size == 0:
        return "empty"
    return "stale" if st.st_mtime * 1000 <= rec["started_ms"] else "ok"


def put_notice(session_id: str, name: str, text: str) -> None:
    _atomic_write(session_dir(session_id) / f"notice-{name}.txt", text)


def claim_notices(session_id: str) -> list[str]:
    """Take every pending notice, oldest first. Each is returned to exactly one caller."""
    d = session_dir(session_id)
    pending = []
    for p in [*d.glob("notice-*.txt"), d / "error-marker"]:
        try:
            pending.append((p.stat().st_mtime_ns, p))
        except FileNotFoundError:
            pass
    texts = []
    for _, p in sorted(pending):
        claimed = p.with_name(f"{p.name}.{uuid.uuid4().hex}.claimed")
        try:
            os.rename(p, claimed)
        except FileNotFoundError:
            continue  # another handler won
        texts.append(_ERROR_NOTICE if p.name == "error-marker" else claimed.read_text())
        claimed.unlink()
    return texts


def _append_log(entry: dict) -> None:
    _private_dir(state_root())
    fd = os.open(state_root() / "errors.jsonl", os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(entry) + "\n")


def log_event(op: str, session_id: str | None, **fields) -> None:
    """Record a fact in errors.jsonl without raising the session's error notice. Never raises."""
    try:
        _append_log({"ts": time.time(), "session": session_id, "op": op, **fields})
    except Exception:
        pass  # the log is the last resort; a handler must still fail open


def _mark_error(session_id: str | None) -> None:
    try:
        d = session_dir(session_id)
        # error-seen outlives the claim, so a session that keeps failing gets one notice, not one per batch
        os.close(os.open(d / "error-seen", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        os.close(os.open(d / "error-marker", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except Exception:
        pass  # already marked, or no usable session id


def log_error(exc: BaseException, op: str, session_id: str | None = None) -> None:
    """Log type and file:line only (brief text must not reach disk) and mark the session. Never raises."""
    tb = exc.__traceback__
    while tb and tb.tb_next:
        tb = tb.tb_next
    where = f"{tb.tb_frame.f_code.co_filename}:{tb.tb_lineno}" if tb else "?"
    log_event(op, session_id, error=type(exc).__name__, where=where)
    _mark_error(session_id)


def _prune_log(cutoff: float) -> None:
    try:
        f = open(state_root() / "errors.jsonl", "r+")
    except FileNotFoundError:
        return
    with f:
        fcntl.flock(f, fcntl.LOCK_EX)
        lines = f.readlines()
        kept = []
        for line in lines:
            try:
                if json.loads(line)["ts"] >= cutoff:
                    kept.append(line)
            except (ValueError, KeyError, TypeError):
                pass  # a torn line has no age to judge by, and nothing can read it
        if len(kept) == len(lines):
            return
        # Rewritten in place: after an os.replace, a writer already waiting for this file's lock would
        # append to the old inode and lose its line.
        f.seek(0)
        f.truncate()
        f.writelines(kept)


def prune(days: int = 14) -> None:
    cutoff = time.time() - days * 86400
    for d in (state_root() / "sessions").glob("*"):
        try:
            if d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except FileNotFoundError:
            pass
    _prune_log(cutoff)


def repo_config(root: str) -> dict | None:
    try:
        return tomllib.loads((Path(root) / ".claude/loom.toml").read_text())
    except FileNotFoundError:
        return None


def log_op(req: dict) -> dict:
    """register.ts reports its own failures here; it sends the error type and location."""
    sid = req.get("session_id")
    log_event(str(req.get("op", "?")), sid, error=str(req.get("error", "?"))[:100],
              where=str(req.get("where", "?"))[:200])
    _mark_error(sid)
    return {}


CLIENT_OPS = {"log": log_op}
