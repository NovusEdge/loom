"""Ownership warning for a coding agent's writes. Standard library only. It warns and never blocks."""

import os

from loom import git, overlap, state


def write(req: dict) -> dict:
    sid, agent_id = req["session_id"], req["agent_id"]
    # Unlocked: coding, repo_root, globs, result_file and started_ms are fixed while the agent runs, and git
    # must run outside the lock.
    rec = state.read(sid)["agents"].get(agent_id)
    if not rec or not rec["coding"] or not rec["repo_root"]:
        return {}
    # git reports toplevels with symlinks resolved, so the path has to be resolved the same way.
    path = os.path.realpath(req["path"])
    top = git.toplevel(path)
    # The brief tells the agent to write its result file, wherever that is.
    if not top or path == rec["result_file"] or not git.same_repo(top,rec["repo_root"]):
        return {}

    rel = os.path.relpath(path, top)
    is_stray = not any(overlap.matches(rel, g) for g in rec["globs"])
    is_new_worktree = top != rec["repo_root"] and not rec["worktree"]
    worktree_base = git.head_at(top, rec["started_ms"]) if is_new_worktree else None
    with state.locked(sid) as doc:
        rec = doc["agents"][agent_id]
        if is_new_worktree and not rec["worktree"]:
            rec.update(worktree=top, worktree_base=worktree_base)
        if is_stray and rel not in rec["strays"]:
            rec["strays"].append(rel)
    if not is_stray:
        return {}
    return {"warning": f"loom: {rel} is outside this task's Owns: ({', '.join(rec['globs'])}). "
                       "If the write is intended, say so in your result."}


CLIENT_OPS = {"write": write}
