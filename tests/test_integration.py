"""Flows that cross loom's modules, driven through hooks/client.py with the requests register.ts sends."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from loom import board, git, state, waves

CLIENT = Path(__file__).resolve().parents[1] / "hooks" / "client.py"
# Under `uv run`, a bare "python3" is the venv's; the mod runs the system one.
PYTHON = shutil.which("python3", path=os.defpath)


# Client requests, as register.ts builds them from hook events; recorded events are in fixtures/recorded.
def call(op, **req):
    out = subprocess.run([PYTHON, "-I", str(CLIENT), op], input=json.dumps(req), capture_output=True,
                         text=True, env=os.environ, timeout=10)
    reply = json.loads(out.stdout)
    assert not reply.get("error"), f"{op} failed: {(state.state_root() / 'errors.jsonl').read_text()}"
    return reply


def dispatch(sid, repo, aid, prompt, resume=None):
    base = {"session_id": sid, "cwd": str(repo), "parent_agent_id": None, "resume_agent_id": resume,
            "prompt": prompt, "description": aid, "is_teammate": False}
    chk = call("spawn_check", **base)
    if chk.get("deny"):
        return chk
    rec = call("spawn_record", **base, pending_key=chk.get("pending_key"), agent_id=aid,
               spawned_ms=int(time.time() * 1000))
    return {**chk, **rec}


def stop(sid, aid, cwd):
    """An allowed stop: SubagentStop, then turn.complete."""
    assert call("subagent_stop", session_id=sid, agent_id=aid, cwd=str(cwd)) == {}
    return call("complete", session_id=sid, agent_id=aid, reason="answer")


@pytest.fixture
def gated(repo):
    (repo / ".claude").mkdir()
    (repo / ".claude/loom.toml").write_text('test = "true"\n')
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "cfg"], check=True)
    return repo


def passing(sid, repo):
    digest = git.tree_digest(str(repo))
    waves.record_test(sid, {"v": 1, "digest_before": digest, "digest_after": digest, "exit": 0,
                            "duration_s": 0.1, "tail": [], "new_untracked": [], "ms": 0})


def test_resumed_coding_agent_is_tracked_and_its_stray_write_is_caught(sid, gated, tmp_path):
    result = tmp_path / "r.md"
    dispatch(sid, gated, "a1", f"Owns: src/board/**\nResult file: {result}")
    result.write_text("done\n")
    assert stop(sid, "a1", gated)["closed"] is True
    passing(sid, gated)
    out = dispatch(sid, gated, "a1", "Apply the review fixes.", resume="a1")
    assert "deny" not in out and out["coding"] is True
    w = call("write", session_id=sid, agent_id="a1", path=str(gated / "src/cli/b.ts"))
    assert "src/cli/b.ts" in w["warning"]
    rec = state.read(sid)["agents"]["a1"]
    assert rec["state"] == "running" and rec["blocks"] == 0 and rec["stop_allowed"] is False


def test_close_notice_lists_a_bash_write_in_the_agents_worktree(sid, gated, tmp_path):
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(gated), "worktree", "add", "-q", "-b", "t1", str(wt)], check=True)
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    call("subagent_stop", session_id=sid, agent_id="a1", cwd=str(wt))
    (wt / "src/cli/b.ts").write_text("sed -i did this\n")
    call("complete", session_id=sid, agent_id="a1", reason="answer")
    texts = call("claim_notice", session_id=sid)["texts"]
    assert any("src/cli/b.ts (worktree changes)" in t for t in texts)


def test_board_agent_receives_only_what_was_posted_after_it_spawned(sid, repo):
    board.post(sid, "", "FACT", "posted before the spawn")
    assert dispatch(sid, repo, "r1", "Board: on\nLook into it.")["board"] is True
    board.post(sid, "", "FACT", "posted after the spawn")
    text = call("deliver", session_id=sid, agent_id="r1")["text"]
    assert "posted after the spawn" in text and "posted before the spawn" not in text
    assert call("deliver", session_id=sid, agent_id="r1") == {}
