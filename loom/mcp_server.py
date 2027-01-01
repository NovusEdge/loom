"""The board and status tools. One process serves the main session and its subagents."""

from typing import Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from loom import board, state, waves

# The server trusts both ids. loom's tool.call hook is the only check: it refuses a call whose ids are
# not the caller's own, and never rewrites them.
mcp = FastMCP("loom", instructions="Every loom tool needs session_id and agent_id: pass the ids loom gave "
                                   'you at start. The main session passes agent_id "".')


def _who(session_id: str, agent_id: str) -> tuple[str, str]:
    try:
        state.session_dir(session_id)
        if agent_id:
            state.check_agent_id(agent_id)
    except ValueError:
        raise ToolError("loom: session_id or agent_id is not valid. Pass the ids loom gave you at start "
                        '(the main session passes agent_id "").') from None
    return session_id, agent_id


@mcp.tool
def board_post(type: Literal["FACT", "FAIL", "CLAIM"], text: str, session_id: str, agent_id: str) -> dict:
    """Post one line (at most 500 characters) to this session's research board. Pass the ids loom gave you at start."""
    sid, aid = _who(session_id, agent_id)
    reply = board.post(sid, aid, type, text)
    if "error" in reply:
        raise ToolError(f"loom: {reply['error']}")
    return reply


@mcp.tool
def board_read(session_id: str, agent_id: str) -> str:
    """Read the research board: a subagent gets its oldest unread notes, main the latest 20. Pass the ids loom gave you at start."""
    sid, aid = _who(session_id, agent_id)
    try:
        entries, waiting = board.read_for(sid, aid)
    except state.LockTimeout:
        raise ToolError("loom: the board is locked by another process. Read again.") from None
    return board.format_entries(entries, waiting) if entries else "loom board: no unread notes."


@mcp.tool
def wave_status(session_id: str, agent_id: str) -> dict:
    """Wave, gate verdict, running agents, warnings, stray writes, latest test, error count. Pass the ids loom gave you at start."""
    sid, _ = _who(session_id, agent_id)
    return waves.status(sid)
