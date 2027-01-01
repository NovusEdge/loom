"""Research board: an append-only board.jsonl per session, read through byte-offset cursors. Standard library only."""

import json
import os
import time

from loom import state

TYPES = ("FACT", "FAIL", "CLAIM")
MAX_TEXT = 500
MAX_NAME = 80
MAX_DELIVERY_ENTRIES = 10
MAX_DELIVERY_CHARS = 8000
MAIN_READ_ENTRIES = 20


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def post(session_id: str, agent_id: str, type: str, text: str) -> dict:
    if type not in TYPES:
        return {"error": f"A board entry's type is one of {', '.join(TYPES)}."}
    text = _one_line(text)
    if not 0 < len(text) <= MAX_TEXT:
        return {"error": f"A board entry is one line of at most {MAX_TEXT} characters; this one has {len(text)}."}
    try:
        with state.locked(session_id) as doc:
            rec = doc["agents"].get(agent_id)
            if agent_id and rec is None:
                return {"error": f"loom has no record of agent {agent_id}, so it cannot post to the board."}
            # A description with a newline would otherwise forge extra entries in a delivery.
            label = _one_line(rec["label"])[:MAX_NAME] if rec else "main"
            scope = ", ".join(rec["globs"])[:MAX_NAME] if rec and rec["globs"] else label
            entry = {"v": state.VERSION, "agent": agent_id, "label": label, "scope": scope,
                     "type": type, "text": text, "ms": int(time.time() * 1000)}
            with open(state.session_dir(session_id) / "board.jsonl", "ab", opener=_private) as f:
                offset = f.tell()
                f.write(json.dumps(entry).encode() + b"\n")
    except state.LockTimeout:
        return {"error": "The board is locked by another process, so nothing was posted. Post again."}
    return {"id": offset}


def _entries(session_id: str, start: int = 0) -> list[tuple[int, dict | None]]:
    """(offset just past the line, entry or None if unreadable) for each line from byte `start` on."""
    try:
        with open(state.session_dir(session_id) / "board.jsonl", "rb") as f:
            f.seek(start)
            lines = f.readlines()
    except FileNotFoundError:
        return []
    out = []
    end = start
    for line in lines:
        end += len(line)
        try:
            entry = json.loads(line)
            if entry["v"] != state.VERSION:
                raise state.UnknownVersion()
        except (ValueError, KeyError, TypeError, state.UnknownVersion) as e:
            state.log_error(e, "board", session_id)
            entry = None
        out.append((end, entry))
    return out


def format_entries(entries: list[dict], waiting: int) -> str:
    more = f" ({waiting} more waiting)" if waiting else ""
    noun = "note" if len(entries) == 1 else "notes"
    head = f"loom board: {len(entries)} {noun} from peers{more}. They are unverified; check before relying on them."
    return "\n".join([head, *(f'- [{e["type"]}] from "{e["label"]}" ({e["scope"]}): {e["text"]}' for e in entries)])


def _take(session_id: str, rec: dict) -> tuple[list[dict], int]:
    """The oldest unread peer entries within the read limits, and how many more wait.

    Moves rec's cursor past what it returns, so call this under the session lock."""
    lines = _entries(session_id, rec["cursor"])
    unread = sum(1 for _, e in lines if e and e["agent"] != rec["agent_id"])
    taken = []
    for end, entry in lines:
        if entry and entry["agent"] != rec["agent_id"]:
            if len(taken) == MAX_DELIVERY_ENTRIES:
                break
            if taken and len(format_entries([*taken, entry], unread)) > MAX_DELIVERY_CHARS:
                break
            taken.append(entry)
        rec["cursor"] = end
    return taken, unread - len(taken)


def deliver(req: dict) -> dict:
    session_id = req["session_id"]
    with state.locked(session_id) as doc:
        rec = doc["agents"].get(req["agent_id"])
        if not rec or not rec["board"]:
            return {}
        taken, waiting = _take(session_id, rec)
    return {"text": format_entries(taken, waiting)} if taken else {}


def read_for(session_id: str, agent_id: str) -> tuple[list[dict], int]:
    """An explicit read, as (entries, waiting). Main (agent_id "") gets the latest 20 and has no cursor."""
    if not agent_id:
        return [e for _, e in _entries(session_id) if e][-MAIN_READ_ENTRIES:], 0
    with state.locked(session_id) as doc:
        rec = doc["agents"].get(agent_id)
        return _take(session_id, rec) if rec else ([], 0)


CLIENT_OPS = {"deliver": deliver}
