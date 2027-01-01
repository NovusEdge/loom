import os
import subprocess
import uuid
from pathlib import Path

from click.testing import CliRunner

from loom import board, cli, git, state

ROOT = Path(__file__).resolve().parents[1]


def run(args, sid, agent="", cwd=None):
    env = {"LOOM_SESSION": sid, "LOOM_AGENT": agent}
    old = os.getcwd()
    os.chdir(cwd or old)
    try:
        return CliRunner().invoke(cli.main, args, env=env)
    finally:
        os.chdir(old)


def configure(repo, command):
    (repo / ".claude").mkdir()
    (repo / ".claude/loom.toml").write_text(f"test = '{command}'\n")


def test_test_records_a_pass_on_the_current_digest(sid, repo):
    configure(repo, "echo ok")
    r = run(["test"], sid, cwd=repo / "src")
    assert r.exit_code == 0
    rec = state.read(sid)["tests"][-1]
    assert rec["exit"] == 0 and rec["digest_before"] == rec["digest_after"] == git.tree_digest(str(repo))
    assert rec["tail"][-1] == "ok"


def test_a_run_that_changes_the_tree_is_not_a_pass_and_names_the_new_files(sid, repo):
    configure(repo, "echo x > coverage.txt")
    r = run(["test"], sid, cwd=repo)
    rec = state.read(sid)["tests"][-1]
    assert rec["digest_before"] != rec["digest_after"]
    assert rec["new_untracked"] == ["coverage.txt"]
    assert r.exit_code != 0 and "coverage.txt" in r.output


def test_an_unreadable_tree_is_not_a_pass(sid, repo, monkeypatch):
    configure(repo, "true")
    monkeypatch.setattr(git, "tree_digest", lambda root: None)
    r = run(["test"], sid, cwd=repo)
    assert r.exit_code != 0 and "does not count as a pass" in r.output


def test_failing_suite_keeps_its_exit_code_and_last_40_lines(sid, repo):
    configure(repo, "seq 100; exit 3")
    r = run(["test"], sid, cwd=repo)
    rec = state.read(sid)["tests"][-1]
    assert r.exit_code == 3 and rec["exit"] == 3 and rec["tail"] == [str(i) for i in range(61, 101)]


def test_the_suite_does_not_inherit_the_loom_venv(repo):
    # On disk, not under tmp_path: /tmp is RAM, and the venv stays warm between runs.
    state_dir = ROOT / ".pytest_cache" / "loom-bin"
    configure(repo, 'echo "venv=$VIRTUAL_ENV uvenv=$UV_PROJECT_ENVIRONMENT"; echo "$PATH"')
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
    env |= {"LOOM_STATE": str(state_dir), "LOOM_SESSION": str(uuid.uuid4()), "LOOM_AGENT": ""}
    r = subprocess.run([str(ROOT / "bin/loom"), "test"], cwd=repo, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "venv= uvenv=\n" in r.stdout
    assert str(state_dir) not in r.stdout


def test_post_from_a_subagent_is_attributed_to_it(sid, repo):
    with state.locked(sid) as doc:
        doc["agents"]["r1"] = state.new_agent(
            agent_id="r1", parent_agent_id=None, label="scout", coding=False, globs=[], inherited=False,
            exports=[], reads=[], board=True, result_file=None, started_ms=0, wave=None, repo_root=None,
            base_head=None, is_teammate=False, cursor=0)
    assert run(["post", "FACT", "found it"], sid, agent="r1", cwd=repo).exit_code == 0
    assert board.read_for(sid, "")[0][-1]["agent"] == "r1"


def test_status_shows_the_board_and_why_a_passed_test_no_longer_opens_the_gate(sid, repo):
    configure(repo, "true")
    assert run(["test"], sid, cwd=repo).exit_code == 0
    with state.locked(sid) as doc:
        doc["coding_stopped"] = True
    assert "next wave: pass" in run(["status"], sid, cwd=repo).output
    (repo / "src/board/a.py").write_text("changed\n")
    board.post(sid, "", "FAIL", "flaky import")
    out = run(["status"], sid, cwd=repo).output
    assert "files changed since" in out and "flaky import" in out
