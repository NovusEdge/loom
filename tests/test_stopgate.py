import os
import subprocess
import time

from loom import state, stopgate


def seed(sid, **over):
    rec = state.new_agent(agent_id=over.pop("agent_id", "a1"), parent_agent_id=None, label="task", coding=True,
                          globs=["src/board/**"], inherited=False, exports=[], reads=[], board=False,
                          result_file=None, started_ms=int(time.time() * 1000), wave=1, base_head=None,
                          repo_root=over.pop("repo_root", None), is_teammate=False, cursor=0)
    rec.update(over)
    with state.locked(sid) as doc:
        doc["agents"][rec["agent_id"]] = rec
    return rec


def test_missing_file_blocks_once_then_allows(sid, tmp_path):
    seed(sid, result_file=str(tmp_path / "r.md"))
    req = {"session_id": sid, "agent_id": "a1", "cwd": str(tmp_path), "stop_hook_active": False}
    assert "r.md" in stopgate.subagent_stop(req)["block"]
    assert stopgate.subagent_stop(req) == {}
    assert state.read(sid)["agents"]["a1"]["stop_allowed"] is True


def test_stub_written_before_the_agent_started_is_stale(sid, tmp_path):
    f = tmp_path / "r.md"
    f.write_text("old run")
    os.utime(f, (time.time() - 600,) * 2)
    seed(sid, result_file=str(f))
    assert "block" in stopgate.subagent_stop({"session_id": sid, "agent_id": "a1", "cwd": str(tmp_path)})


def test_another_plugin_setting_stop_hook_active_does_not_skip_the_block(sid, tmp_path):
    seed(sid, result_file=str(tmp_path / "r.md"))
    req = {"session_id": sid, "agent_id": "a1", "cwd": str(tmp_path), "stop_hook_active": True}
    assert "block" in stopgate.subagent_stop(req)


def test_fresh_file_allows_at_once_and_handback_is_denied_once(sid, tmp_path):
    # Backdated: file mtimes are coarser than time.time(), so a file written right after seed can read as stale.
    seed(sid, agent_id="a2", result_file=str(tmp_path / "r2.md"), started_ms=int(time.time() * 1000) - 1000)
    assert "deny" in stopgate.handback({"session_id": sid, "agent_id": "a2"})
    assert stopgate.handback({"session_id": sid, "agent_id": "a2"}) == {}
    (tmp_path / "r2.md").write_text("done")
    assert stopgate.subagent_stop({"session_id": sid, "agent_id": "a2", "cwd": str(tmp_path)}) == {}


def test_stop_from_a_worktree_records_it_and_a_later_stop_elsewhere_keeps_it(sid, repo, tmp_path):
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", str(wt)], check=True)
    seed(sid, repo_root=str(repo))
    stopgate.subagent_stop({"session_id": sid, "agent_id": "a1", "cwd": str(repo)})
    assert state.read(sid)["agents"]["a1"]["worktree"] is None
    stopgate.subagent_stop({"session_id": sid, "agent_id": "a1", "cwd": str(wt / "src")})
    stopgate.subagent_stop({"session_id": sid, "agent_id": "a1", "cwd": str(tmp_path)})
    assert state.read(sid)["agents"]["a1"]["worktree"] == str(wt)
