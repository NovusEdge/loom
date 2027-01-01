"""Result-file stop gate. Standard library only."""

from loom import git, state


def _block_text(rec: dict) -> str:
    return f"Write your result to {rec['result_file']} before you finish."


def subagent_stop(req: dict) -> dict:
    sid, agent_id = req["session_id"], req["agent_id"]
    # SubagentStop also fires for internal and workflow agents that have no record.
    seen = state.read(sid)["agents"].get(agent_id)
    if not seen:
        return {}
    # The cwd can be another repo than the agent's (main `cd`-ed away), so only a worktree of its own counts.
    # Unlocked: repo_root and started_ms are fixed while the agent runs, and git must run outside the lock.
    worktree = worktree_base = None
    repo_root = seen["repo_root"]
    if repo_root and not seen["worktree"] and req.get("cwd"):
        top = git.toplevel(req["cwd"])
        if top and top != repo_root and git.same_repo(top, repo_root):
            worktree = top
            worktree_base = git.head_at(top, seen["started_ms"])
    with state.locked(sid) as doc:
        rec = doc["agents"].get(agent_id)
        if rec is None:
            return {}
        if worktree and not rec["worktree"]:
            rec.update(worktree=worktree, worktree_base=worktree_base)
        file_state = state.result_file_state(rec)
        # stop_hook_active is not consulted: another plugin's stop hook can set it before loom has blocked.
        if file_state not in (None, "ok"):
            if rec["blocks"] == 0:
                rec["blocks"] = 1
                return {"block": _block_text(rec)}
            state.log_event("stop_allowed_without_result", sid, agent_id=agent_id, file_state=file_state)
        rec["stop_allowed"] = True
    return {}


def handback(req: dict) -> dict:
    """In auto mode the report goes out before SubagentStop fires, so the same check denies the handback once."""
    with state.locked(req["session_id"]) as doc:
        rec = doc["agents"].get(req["agent_id"])
        if rec and not rec["handback_denied"] and state.result_file_state(rec) not in (None, "ok"):
            rec["handback_denied"] = True
            return {"deny": _block_text(rec)}
    return {}


CLIENT_OPS = {"subagent_stop": subagent_stop, "handback": handback}
