"""Result-file stop gate. Standard library only."""

from loom import git, state


def _block_text(rec: dict) -> str:
    return f"Write your result to {rec['result_file']} before you finish."


def subagent_stop(req: dict) -> dict:
    sid, agent_id = req["session_id"], req["agent_id"]
    # SubagentStop also fires for internal and workflow agents that have no record.
    if agent_id not in state.read(sid)["agents"]:
        return {}
    top = git.toplevel(req["cwd"]) if req.get("cwd") else None
    with state.locked(sid) as doc:
        rec = doc["agents"].get(agent_id)
        if rec is None:
            return {}
        if top and top != rec["repo_root"] and not rec["worktree"]:
            rec["worktree"] = top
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
