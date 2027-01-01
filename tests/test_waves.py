import fcntl
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from loom import git, state, waves

CLIENT = Path(__file__).resolve().parents[1] / "hooks" / "client.py"


# Client requests, as register.ts builds them from hook events; recorded events are in fixtures/recorded.
def call(op, **req):
    out = subprocess.run([sys.executable, "-I", str(CLIENT), op], input=json.dumps(req), capture_output=True,
                         text=True, env=os.environ, timeout=10)
    return json.loads(out.stdout)


def check(sid, repo, prompt, desc, parent=None, resume=None):
    return call("spawn_check", session_id=sid, cwd=str(repo), parent_agent_id=parent, resume_agent_id=resume,
                prompt=prompt, description=desc, is_teammate=False)


def dispatch(sid, repo, aid, prompt, parent=None, resume=None, desc=None):
    chk = check(sid, repo, prompt, desc or aid, parent, resume)
    if chk.get("deny"):
        return chk
    rec = call("spawn_record", session_id=sid, cwd=str(repo), parent_agent_id=parent, resume_agent_id=resume,
               prompt=prompt, description=desc or aid, is_teammate=False, pending_key=chk.get("pending_key"),
               agent_id=aid, spawned_ms=int(time.time() * 1000))
    return {**chk, **rec}


def stop(sid, aid, allowed=True):
    if allowed:
        with state.locked(sid) as doc:
            doc["agents"][aid]["stop_allowed"] = True
    return call("complete", session_id=sid, agent_id=aid, reason="answer")


def commit(repo, message):
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", message], check=True)


@pytest.fixture
def gated(repo):
    (repo / ".claude").mkdir()
    (repo / ".claude/loom.toml").write_text('test = "true"\n')
    commit(repo, "cfg")
    return repo


def passing(sid, repo):
    d = git.tree_digest(str(repo))
    waves.record_test(sid, {"v": 1, "digest_before": d, "digest_after": d, "exit": 0, "duration_s": 0.1,
                            "tail": [], "new_untracked": [], "ms": 0})


def claimed(sid):
    return "\n".join(call("claim_notice", session_id=sid)["texts"])


def together(*jobs):
    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(lambda job: job(), jobs))


def test_five_spawns_held_behind_the_lock_land_in_one_wave(sid, gated):
    lf = open(state.session_dir(sid) / "lock", "a")
    fcntl.flock(lf, fcntl.LOCK_EX)
    threads = [threading.Thread(target=dispatch, args=(sid, gated, f"a{i}", f"Owns: src/m{i}/**")) for i in range(5)]
    for t in threads:
        t.start()
    time.sleep(0.4)
    assert state.read(sid)["agents"] == {}
    fcntl.flock(lf, fcntl.LOCK_UN)
    lf.close()
    for t in threads:
        t.join()
    doc = state.read(sid)
    assert len(doc["agents"]) == 5 and len(doc["waves"]) == 1
    assert {r["wave"] for r in doc["agents"].values()} == {1}


def test_lock_timeout_returns_in_about_a_second_logs_and_changes_nothing(sid, gated, state_root):
    lf = open(state.session_dir(sid) / "lock", "a")
    fcntl.flock(lf, fcntl.LOCK_EX)
    threading.Timer(2.0, lambda: (fcntl.flock(lf, fcntl.LOCK_UN), lf.close())).start()
    t0 = time.monotonic()
    out = check(sid, gated, "Owns: src/**", "d")
    assert 0.9 < time.monotonic() - t0 < 1.6
    assert "deny" not in out
    assert json.loads((state_root / "errors.jsonl").read_text().splitlines()[-1])["error"] == "LockTimeout"
    time.sleep(1.2)
    assert state.read(sid)["waves"] == []


def test_research_agent_outliving_the_coding_wave_does_not_hold_it(sid, gated):
    dispatch(sid, gated, "r1", "Find prior art.")
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    assert stop(sid, "a1")["closed"] is True
    assert state.read(sid)["agents"]["r1"]["state"] == "running"


def test_denied_dispatch_leaves_no_ghost_and_the_next_wave_opens(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    stop(sid, "a1")
    assert "deny" in dispatch(sid, gated, "a2", "Owns: src/cli/**")
    passing(sid, gated)
    assert "deny" not in dispatch(sid, gated, "a2", "Owns: src/cli/**")
    assert stop(sid, "a2")["closed"] is True
    assert [w["n"] for w in state.read(sid)["waves"]] == [1, 2]


def test_stop_for_an_unknown_id_changes_nothing(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    before = state.read(sid)
    call("complete", session_id=sid, agent_id="internal-fork", reason="answer")
    assert state.read(sid) == before


def test_agent_missing_from_the_list_is_lost_and_closes_the_wave(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    out = call("reconcile", session_id=sid, listed=[])
    assert out["closed"] is True and state.read(sid)["agents"]["a1"]["state"] == "lost"


def test_gate_denies_an_uncommitted_edit_after_a_pass(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    stop(sid, "a1")
    passing(sid, gated)
    (gated / "src/board/a.py").write_text("edited, not committed\n")
    out = dispatch(sid, gated, "a2", "Owns: src/cli/**")
    assert "another tree" in out["deny"] and "wave 2" in out["deny"] and 'loom override "<reason>"' in out["deny"]


def test_override_covers_three_dispatches_in_one_message(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    stop(sid, "a1")
    waves.override(sid, "fixer for red tree")
    results = together(*(lambda i=i: dispatch(sid, gated, f"b{i}", f"Owns: src/m{i}/**") for i in range(3)))
    assert all("deny" not in r for r in results)
    doc = state.read(sid)
    assert doc["override"] is None and doc["waves"][-1]["verdict"] == "override"
    assert "deny" not in dispatch(sid, gated, "c1", "Owns: src/x/**")
    for i in range(3):
        stop(sid, f"b{i}")
    stop(sid, "c1")
    assert "deny" in dispatch(sid, gated, "d1", "Owns: src/y/**")


def test_join_after_head_moves_is_allowed(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    stop(sid, "a1")
    passing(sid, gated)
    dispatch(sid, gated, "a2", "Owns: src/cli/**")
    (gated / "ledger.txt").write_text("x")
    commit(gated, "l")
    assert "deny" not in dispatch(sid, gated, "a3", "Owns: docs/**")


def test_overlap_and_contract_warnings_name_both_agents(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**\nChanges exports: briefs.parse", desc="parser")
    out = dispatch(sid, gated, "a2", "Owns: src/board/new.py\nReads: parse", desc="board")
    text = "\n".join(out["warnings"])
    assert '"parser"' in text and '"board"' in text and "src/board/**" in text and "briefs.parse" in text


def test_nested_agent_inherits_globs_and_is_not_checked_against_its_parent(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**\nChanges exports: briefs.parse")
    out = dispatch(sid, gated, "a1c", "Help with tests.", parent="a1")
    assert out["coding"] is True and out["warnings"] == []
    assert state.read(sid)["agents"]["a1c"]["globs"] == ["src/board/**"]


def test_two_concurrent_claims_deliver_the_close_notice_once(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    stop(sid, "a1")
    outs = together(*[lambda: call("claim_notice", session_id=sid)] * 2)
    texts = outs[0]["texts"] + outs[1]["texts"]
    assert len([t for t in texts if "wave 1 closed" in t]) == 1


def test_each_spawns_warnings_wait_for_main_and_none_overwrites_another(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**", desc="one")
    dispatch(sid, gated, "a2", "Owns: src/board/**", desc="two")
    dispatch(sid, gated, "r1", "- Owns: src/x/**\nResult file: notes/r.md", desc="three")
    text = claimed(sid)
    assert '"two" and "one"' in text
    assert '"- Owns: src/x/**"' in text and '"Result file: notes/r.md". loom ignores this result file.' in text


def test_gate_never_passes_an_unread_failed_or_self_changing_run(sid):
    def allowed(digest, *tests):
        return waves.gate_verdict({**state.empty_doc(), "coding_stopped": True, "tests": list(tests)}, digest, True)[0]

    good = {"digest_before": "d", "digest_after": "d", "exit": 0}
    assert allowed("d", good)
    assert not allowed(None, {"digest_before": None, "digest_after": None, "exit": 0})
    assert not allowed("d", good, {**good, "exit": 2})
    assert not allowed("d", {**good, "digest_after": "e"})


def test_resumed_coding_agent_opens_a_gated_wave_and_keeps_its_globs(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**\nResult file: /tmp/old.md")
    stop(sid, "a1")
    assert "deny" in dispatch(sid, gated, "a1", "Fix the bug.", resume="a1")
    passing(sid, gated)
    dispatch(sid, gated, "a1", "Fix the bug.\nResult file: /tmp/new.md", resume="a1")
    doc = state.read(sid)
    rec = doc["agents"]["a1"]
    assert (rec["state"], rec["globs"], rec["stop_allowed"]) == ("running", ["src/board/**"], False)
    assert rec["result_file"].endswith("new.md")
    assert doc["waves"][-1]["n"] == 2 and doc["waves"][-1]["members"] == ["a1"]
    assert stop(sid, "a1")["closed"] is True


def test_close_notice_reports_bash_strays_in_a_worktree_but_not_the_result_file(sid, gated, tmp_path):
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(gated), "worktree", "add", "-q", "-b", "t1", str(wt)], check=True)
    dispatch(sid, gated, "a1", f"Owns: src/board/**\nResult file: {wt.resolve()}/report.md")
    dispatch(sid, gated, "a2", f"Owns: docs/**\nResult file: {tmp_path}/none.md")
    (wt / "src/cli/b.ts").write_text("changed through bash\n")
    (wt / "src/board/a.py").write_text("inside the globs\n")
    (wt / "report.md").write_text("done\n")
    with state.locked(sid) as doc:
        doc["agents"]["a1"]["worktree"] = str(wt.resolve())
    for aid in ("a1", "a2"):
        call("complete", session_id=sid, agent_id=aid, reason="answer")
    text = claimed(sid)
    assert "none.md is missing" in text
    assert "a1: src/cli/b.ts (worktree changes)" in text
    assert "src/board/a.py" not in text and "report.md (worktree" not in text
    assert "Dirty worktree: a1." in text


def git_at(seconds, where, *args):
    """Run git with the reflog dated `seconds` from now, which is what dates a commit against a spawn."""
    env = {**os.environ, "GIT_COMMITTER_DATE": f"@{int(time.time()) + seconds} +0000"}
    subprocess.run(["git", "-C", str(where), *args], check=True, capture_output=True, env=env)


@pytest.mark.parametrize("added_at, adopted_by", [(-100, "subagent_stop"), (5, "write")],
                         ids=["worktree older than the spawn", "worktree added after the spawn"])
def test_close_notice_leaves_out_commits_the_branch_had_before_the_spawn(sid, gated, tmp_path, added_at,
                                                                         adopted_by):
    git_at(-200, gated, "switch", "-qc", "t1")
    (gated / "src/cli/b.ts").write_text("an earlier agent's commit\n")
    git_at(-200, gated, "commit", "-qam", "earlier")
    git_at(-200, gated, "switch", "-q", "main")
    wt = (tmp_path / "wt").resolve()
    if added_at < 0:
        git_at(added_at, gated, "worktree", "add", "-q", str(wt), "t1")
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    if added_at > 0:
        git_at(added_at, gated, "worktree", "add", "-q", str(wt), "t1")
    (wt / "docs/x.md").write_text("this agent, outside its globs\n")
    git_at(10, wt, "commit", "-qam", "mine")
    (wt / "src/board/a.py").write_text("this agent, inside its globs\n")
    call(adopted_by, session_id=sid, agent_id="a1", cwd=str(wt), path=str(wt / "src/board/a.py"))
    stop(sid, "a1")
    assert "Writes outside Owns: a1: docs/x.md (worktree changes)\n" in claimed(sid)


def test_close_notice_leaves_out_commits_the_agent_removed_from_its_branch(sid, gated, tmp_path):
    git_at(-200, gated, "switch", "-qc", "stale")
    (gated / "src/cli/b.ts").write_text("an earlier agent's commit\n")
    git_at(-200, gated, "commit", "-qam", "earlier")
    git_at(-200, gated, "switch", "-q", "main")
    wt = (tmp_path / "wt").resolve()
    git_at(-100, gated, "worktree", "add", "-q", str(wt), "stale")
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    git_at(10, wt, "reset", "-q", "--hard", "main")
    (wt / "docs/x.md").write_text("this agent, outside its globs\n")
    git_at(10, wt, "commit", "-qam", "mine")
    call("subagent_stop", session_id=sid, agent_id="a1", cwd=str(wt))
    stop(sid, "a1")
    assert "Writes outside Owns: a1: docs/x.md (worktree changes)\n" in claimed(sid)


def test_join_after_a_member_stopped_says_its_work_is_untested(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**", desc="one")
    dispatch(sid, gated, "a2", "Owns: src/cli/**", desc="two")
    stop(sid, "a1")
    out = dispatch(sid, gated, "a3", "Owns: docs/**", desc="three")
    assert any('after "one" stopped' in w for w in out["warnings"])


def test_aborting_the_last_pending_spawn_still_sends_the_members_notice(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    chk = check(sid, gated, "Owns: src/cli/**", "a2")
    assert stop(sid, "a1")["closed"] is False
    call("spawn_abort", session_id=sid, pending_key=chk["pending_key"])
    assert "wave 1 closed" in claimed(sid)


def test_spawn_recorded_without_its_check_is_still_coding_and_joins_the_wave(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    # What register.ts sends when spawn_check timed out or was killed: no pending_key.
    out = call("spawn_record", session_id=sid, cwd=str(gated), parent_agent_id=None, resume_agent_id=None,
               prompt="Owns: src/cli/**", description="a2", is_teammate=False, agent_id="a2",
               spawned_ms=int(time.time() * 1000))
    assert out["coding"] is True
    assert stop(sid, "a1")["closed"] is False
    assert stop(sid, "a2")["closed"] is True


def test_leaked_spawn_expires_and_the_next_dispatch_is_gated_not_joined(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    check(sid, gated, "Owns: src/cli/**", "ghost")  # never recorded nor aborted
    assert stop(sid, "a1")["closed"] is False
    with state.locked(sid) as doc:
        for entry in doc["pending"].values():
            entry["ms"] -= waves.PENDING_TTL_MS
    out = check(sid, gated, "Owns: src/cli/**", "late")
    assert "deny" in out and out["notice"] is True
    assert "wave 1 closed" in claimed(sid)
    passing(sid, gated)
    assert check(sid, gated, "Owns: src/cli/**", "late")["warnings"] == []


def test_resumed_agent_leaves_its_old_strays_and_worktree_behind(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    with state.locked(sid) as doc:
        doc["agents"]["a1"].update(strays=["docs/stray.md"], worktree=str(gated), base_head="0" * 40)
    stop(sid, "a1")
    claimed(sid)
    passing(sid, gated)
    (gated / "wave-one.txt").write_text("x")
    commit(gated, "merged wave 1")
    passing(sid, gated)
    dispatch(sid, gated, "a1", "Fix it.", resume="a1")
    rec = state.read(sid)["agents"]["a1"]
    assert (rec["strays"], rec["worktree"], rec["base_head"]) == ([], None, git.head(str(gated)))
    stop(sid, "a1")
    assert "docs/stray.md" not in claimed(sid)


def test_dispatch_denied_by_core_gives_the_override_and_the_wave_number_back(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    stop(sid, "a1")
    waves.override(sid, "fixer")
    chk = check(sid, gated, "Owns: src/cli/**", "a2")
    call("spawn_abort", session_id=sid, pending_key=chk["pending_key"])
    assert "deny" not in dispatch(sid, gated, "a2", "Owns: src/cli/**")
    assert [(w["n"], w["verdict"]) for w in state.read(sid)["waves"]] == [(1, "first"), (2, "override")]


def untested_repo(path):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_gate_stays_on_the_sessions_repo_when_main_leaves_it(sid, gated, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    other = untested_repo(tmp_path / "other")
    root = str(gated.resolve())
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    stop(sid, "a1")
    claimed(sid)
    for cwd in (plain, other):
        deny = dispatch(sid, cwd, "a2", "Owns: src/cli/**")["deny"]
        assert f"the gate still applies to {root}" in deny
    passing(sid, gated)
    out = dispatch(sid, plain, "a2", "Owns: src/cli/**")
    assert f"main's directory is {plain}; the gate still applies to {root}." in "\n".join(out["warnings"])
    assert state.read(sid)["agents"]["a2"]["repo_root"] == root
    # A join repeats nothing: the wave's first dispatch already told main.
    assert "main's directory" not in "\n".join(dispatch(sid, plain, "a3", "Owns: docs/**")["warnings"])
    stop(sid, "a2")
    stop(sid, "a3")
    assert "opens once `loom test` passes" in claimed(sid)


def gated_repo(path):
    untested_repo(path)
    (path / ".claude").mkdir()
    (path / ".claude/loom.toml").write_text('test = "true"\n')
    return path


def test_only_a_wave_that_opens_moves_the_gate_to_another_repo(sid, gated, tmp_path):
    other = gated_repo(tmp_path / "other")
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    stop(sid, "a1")
    passing(sid, gated)
    assert "deny" in dispatch(sid, other, "a2", "Owns: src/cli/**")
    assert "deny" not in dispatch(sid, tmp_path, "a2", "Owns: src/cli/**")
    stop(sid, "a2")
    passing(sid, other)
    assert "deny" not in dispatch(sid, other, "a3", "Owns: src/cli/**")
    stop(sid, "a3")
    (other / "edit.txt").write_text("x")
    # The first repo's pass still matches its tree, but the gate is on the second one now.
    assert "deny" in dispatch(sid, tmp_path, "a4", "Owns: src/cli/**")


def test_agent_is_recorded_on_the_repo_its_spawn_was_checked_on(sid, gated, tmp_path):
    other = gated_repo(tmp_path / "other")
    chk =check(sid, gated, "Owns: src/cli/**", "a1")
    call("spawn_record", session_id=sid, cwd=str(other), parent_agent_id=None, resume_agent_id=None,
         prompt="Owns: src/cli/**", description="a1", is_teammate=False, pending_key=chk["pending_key"],
         agent_id="a1", spawned_ms=int(time.time() * 1000))
    assert state.read(sid)["agents"]["a1"]["repo_root"] == str(gated.resolve())


def test_nested_agent_takes_its_parents_repo_when_main_has_moved(sid, gated, tmp_path):
    other = untested_repo(tmp_path / "other")
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    dispatch(sid, other, "a1c", "Help with tests.", parent="a1")
    assert state.read(sid)["agents"]["a1c"]["repo_root"] == str(gated.resolve())


def test_stop_in_another_repo_is_not_taken_for_the_agents_worktree(sid, gated, tmp_path):
    other = untested_repo(tmp_path / "other")
    (other / "dirty.txt").write_text("not this agent's")
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    call("subagent_stop", session_id=sid, agent_id="a1", cwd=str(other))
    stop(sid, "a1")
    text = claimed(sid)
    assert "wave 1 closed" in text
    assert "dirty.txt" not in text and "Dirty worktree" not in text


def test_gate_off_notice_is_flagged_for_delivery(sid, repo):
    assert check(sid, repo, "Owns: src/board/**", "a1")["notice"] is True


def test_reconcile_without_a_list_returns_the_running_sets_and_loses_nobody(sid, gated):
    dispatch(sid, gated, "a1", "Owns: src/board/**\nBoard: on")
    out = call("session_start", session_id=sid, cwd=str(gated), listed=None)
    assert (out["coding"], out["board"]) == (["a1"], ["a1"])
    assert state.read(sid)["agents"]["a1"]["state"] == "running"


def test_hanging_git_neither_outlives_the_client_nor_loses_the_close_notice(sid, gated, tmp_path, monkeypatch):
    dispatch(sid, gated, "a1", "Owns: src/board/**")
    with state.locked(sid) as doc:
        doc["agents"]["a1"]["worktree"] = str(gated)
    fake = tmp_path / "bin" / "git"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nexec sleep 10\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    t0 = time.monotonic()
    assert call("complete", session_id=sid, agent_id="a1", reason="answer")["closed"] is True
    assert time.monotonic() - t0 < 1.5
    text = claimed(sid)
    assert "wave 1 closed" in text and "check these worktrees by hand: a1" in text
