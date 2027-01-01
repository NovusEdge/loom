import subprocess
import time

from loom import state, writes


def seed(sid, **over):
    rec = state.new_agent(agent_id=over.pop("agent_id", "a1"), parent_agent_id=None, label="task", coding=True,
                          globs=over.pop("globs", ["src/board/**"]), inherited=False, exports=[], reads=[], board=False,
                          result_file=None, started_ms=int(time.time() * 1000), wave=1, base_head=None,
                          repo_root=over.pop("repo_root", None), is_teammate=False, cursor=0)
    rec.update(over)
    with state.locked(sid) as doc:
        doc["agents"][rec["agent_id"]] = rec
    return rec


def write(sid, path):
    return writes.write({"session_id": sid, "agent_id": "a1", "path": str(path)})


def agent(sid):
    return state.read(sid)["agents"]["a1"]


def test_write_in_a_worktree_inside_the_globs_is_not_stray(sid, repo, tmp_path):
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "t1", str(wt)], check=True)
    seed(sid, repo_root=str(repo.resolve()))
    assert write(sid, wt / "src/board/new.py") == {}
    assert agent(sid)["worktree"] == str(wt.resolve())


def test_write_outside_the_globs_warns_and_is_recorded_once(sid, repo):
    seed(sid, repo_root=str(repo.resolve()))
    assert "src/cli/b.ts" in write(sid, repo / "src/cli/b.ts")["warning"]
    write(sid, repo / "src/cli/b.ts")
    assert agent(sid)["strays"] == ["src/cli/b.ts"]


def test_writes_outside_any_repo_or_in_another_repo_are_ignored(sid, repo, tmp_path):
    seed(sid, repo_root=str(repo.resolve()))
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    for p in (tmp_path / "scratch/notes.md", tmp_path / ".claude/CLAUDE.md", other / "x.py"):
        assert write(sid, p) == {}
    assert agent(sid)["strays"] == []


def test_path_through_a_symlink_is_matched_against_the_resolved_repo(sid, repo, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(repo)
    seed(sid, repo_root=str(repo.resolve()))
    assert write(sid, link / "src/board/new.py") == {}


def test_the_result_file_inside_the_repo_is_not_stray(sid, repo):
    result = repo.resolve() / "notes/t1.md"
    seed(sid, repo_root=str(repo.resolve()), result_file=str(result))
    assert write(sid, result) == {}
    assert agent(sid)["strays"] == []


def test_a_bare_directory_in_owns_covers_the_files_below_it(sid, repo):
    seed(sid, repo_root=str(repo.resolve()), globs=["src/board"])
    assert write(sid, repo / "src/board/new.py") == {}
    assert "src/boardroom.py" in write(sid, repo / "src/boardroom.py")["warning"]
