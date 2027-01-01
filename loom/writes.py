"""Ownership warning for a coding agent's writes. Standard library only. It warns and never blocks."""

import os

from loom import git, overlap, state


def _common_dir(top: str) -> str | None:
    return git._line(git._git(top, "rev-parse", "--path-format=absolute", "--git-common-dir"))


def _same_repo(top: str, repo_root: str) -> bool:
    if top == repo_root:
        return True
    common = _common_dir(top)
    return common is not None and common == _common_dir(repo_root)


def write(req: dict) -> dict:
    sid, agent_id = req["session_id"], req["agent_id"]
    # Unlocked: coding, repo_root, globs and result_file are fixed at spawn, and git must run outside the lock.
    rec = state.read(sid)["agents"].get(agent_id)
    if not rec or not rec["coding"] or not rec["repo_root"]:
        return {}
    # git reports toplevels with symlinks resolved, so the path has to be resolved the same way.
    path = os.path.realpath(req["path"])
    top = git.toplevel(path)
    # The brief tells the agent to write its result file, wherever that is.
    if not top or path == rec["result_file"] or not _same_repo(top, rec["repo_root"]):
        return {}

    rel = os.path.relpath(path, top)
    is_stray = not any(overlap.matches(rel, g) for g in rec["globs"])
    with state.locked(sid) as doc:
        rec = doc["agents"][agent_id]
        if top != rec["repo_root"] and not rec["worktree"]:
            rec["worktree"] = top
        if is_stray and rel not in rec["strays"]:
            rec["strays"].append(rel)
    if not is_stray:
        return {}
    return {"warning": f"loom: {rel} is outside this task's Owns: ({', '.join(rec['globs'])}). "
                       "If the write is intended, say so in your result."}


CLIENT_OPS = {"write": write}
