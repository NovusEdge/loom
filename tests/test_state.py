import json
import os
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from loom import state

CLIENT = Path(__file__).resolve().parents[1] / "hooks" / "client.py"


def test_non_canonical_session_id_never_becomes_a_path(state_root):
    for bad in ("../etc", "0B4D7A52-5F43-4C49-9A7E-1D2F3C4B5A69", "x"):
        with pytest.raises(ValueError):
            state.session_dir(bad)
    assert not (state_root / "sessions").exists() or not any((state_root / "sessions").iterdir())


def test_session_dir_and_state_are_private(sid, state_root):
    with state.locked(sid) as doc:
        doc["agents"]["a1"] = {"v": 1, "agent_id": "a1"}
    d = state.session_dir(sid)
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE((d / "state.json").stat().st_mode) == 0o600


def test_unknown_version_reads_as_empty_and_is_logged(sid, state_root):
    d = state.session_dir(sid)
    (d / "state.json").write_text(json.dumps({"v": 2, "agents": {"a1": {}}}))
    assert state.read(sid)["agents"] == {}
    errs = [json.loads(l) for l in (state_root / "errors.jsonl").read_text().splitlines()]
    assert errs[-1]["error"] == "UnknownVersion"


def test_corrupt_state_is_set_aside_by_the_writer_not_overwritten(sid):
    d = state.session_dir(sid)
    (d / "state.json").write_text('{"v": 1, "agents": {"a1"')
    state.read(sid)
    assert (d / "state.json").exists()
    with state.locked(sid) as doc:
        doc["coding_stopped"] = True
    [bad] = d.glob("state.json.bad-*")
    assert bad.read_text() == '{"v": 1, "agents": {"a1"'
    assert state.read(sid)["coding_stopped"] is True


def test_exception_inside_lock_saves_nothing(sid):
    with state.locked(sid) as doc:
        doc["coding_stopped"] = True
    with pytest.raises(RuntimeError):
        with state.locked(sid) as doc:
            doc["coding_stopped"] = False
            raise RuntimeError
    assert state.read(sid)["coding_stopped"] is True


def test_result_file_states(tmp_path):
    f = tmp_path / "r.md"
    rec = {"result_file": str(f), "started_ms": int(time.time() * 1000)}
    assert state.result_file_state(rec) == "missing"
    f.write_text("")
    assert state.result_file_state(rec) == "empty"
    f.write_text("x")
    os.utime(f, (time.time() - 3600,) * 2)
    assert state.result_file_state(rec) == "stale"
    f.write_text("done")
    assert state.result_file_state(rec) == "ok"
    assert state.result_file_state({"result_file": None, "started_ms": 0}) is None


def test_notices_are_claimed_once_across_processes(sid):
    state.put_notice(sid, "wave-1", "wave 1 closed")
    code = f"import sys; sys.path.insert(0, {str(CLIENT.parents[1])!r}); from loom import state; print(len(state.claim_notices({sid!r})))"
    procs = [subprocess.Popen([sys.executable, "-I", "-c", code], stdout=subprocess.PIPE, env=os.environ) for _ in range(4)]
    counts = sorted(int(p.communicate()[0]) for p in procs)
    assert counts == [0, 0, 0, 1]


def test_client_fails_open_and_marks_the_first_error(sid, state_root):
    out = subprocess.run([sys.executable, "-I", str(CLIENT), "no_such_op"], input="{}", capture_output=True, text=True)
    assert out.returncode == 0 and json.loads(out.stdout) == {"ok": False, "error": True}
    out = subprocess.run([sys.executable, "-I", str(CLIENT), "log"], input="not json", capture_output=True, text=True)
    assert out.returncode == 0 and json.loads(out.stdout)["error"] is True
    line = (state_root / "errors.jsonl").read_text().splitlines()[-1]
    assert "not json" not in line


def test_prune_drops_only_old_log_lines(state_root):
    state.log_event("old", None)
    log = state_root / "errors.jsonl"
    entry = json.loads(log.read_text())
    log.write_text(json.dumps({**entry, "ts": time.time() - 15 * 86400}) + "\ntorn{\n")
    state.log_event("new", None)
    state.prune(14)
    state.log_event("after", None)
    assert [json.loads(line)["op"] for line in log.read_text().splitlines()] == ["new", "after"]


def test_prune_removes_only_old_sessions(state_root, sid):
    old = str(uuid.uuid4())
    for s in (sid, old):
        with state.locked(s):
            pass
    past = time.time() - 15 * 86400
    os.utime(state.session_dir(old), (past, past))
    state.prune(14)
    assert state.session_dir(sid).exists()
    assert not (state_root / "sessions" / old).exists()
