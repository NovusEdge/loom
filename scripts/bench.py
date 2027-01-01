"""Wall time of each client.py op against register.ts's 1.5 s call timeout: `uv run python scripts/bench.py`.

The fixture repo has a handful of files, so the git share is a floor: digest and status grow with the tree.
"""

import json
import os
import shutil
import statistics
import subprocess
import tempfile
import time
import uuid
from collections import defaultdict
from pathlib import Path

from loom import board

CLIENT = Path(__file__).resolve().parents[1] / "hooks" / "client.py"
PYTHON = shutil.which("python3", path=os.defpath)  # the mod's python3, not the venv's
BUDGET_MS = 1500
RUNS = 30

times: dict[str, list[float]] = defaultdict(list)


def call(op: str, label: str | None = None, **req) -> dict:
    start = time.perf_counter()
    out = subprocess.run([PYTHON, "-I", str(CLIENT), op], input=json.dumps(req), capture_output=True,
                         text=True, check=True, timeout=30)
    elapsed = (time.perf_counter() - start) * 1000
    reply = json.loads(out.stdout)
    if reply.get("error") or reply.get("deny"):
        raise SystemExit(f"{op}: {reply}")  # a failed op returns early and would report a false time
    if label:
        times[label].append(elapsed)
    return reply


def run_git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(root: Path) -> Path:
    repo = root / "repo"
    repo.mkdir()
    run_git(repo, "init", "-q", "-b", "main")
    run_git(repo, "config", "user.email", "t@t")
    run_git(repo, "config", "user.name", "t")
    for name in ("src/board/a.py", "src/cli/b.ts", "docs/x.md", ".claude/loom.toml"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text('test = "true"\n')
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", "init")
    return repo


def dispatch(sid: str, repo: Path, aid: str, prompt: str, timed: bool = False) -> None:
    base = {"session_id": sid, "cwd": str(repo), "parent_agent_id": None, "resume_agent_id": None,
            "prompt": prompt, "description": aid, "is_teammate": False}
    check = call("spawn_check", "spawn_check" if timed else None, **base)
    call("spawn_record", "spawn_record" if timed else None, **base, pending_key=check.get("pending_key"),
         agent_id=aid, spawned_ms=int(time.time() * 1000))


def bench_ops(repo: Path) -> None:
    for _ in range(RUNS):
        sid = str(uuid.uuid4())
        call("session_start", "session_start", session_id=sid, cwd=str(repo), listed=[])
        dispatch(sid, repo, "a1", "Owns: src/board/**", timed=True)
        dispatch(sid, repo, "r1", "Board: on")
        board.post(sid, "", "FACT", "x" * board.MAX_TEXT)
        call("deliver", "deliver", session_id=sid, agent_id="r1")
        call("write", "write", session_id=sid, agent_id="a1", path=str(repo / "src/cli/b.ts"))
        call("handback", "handback", session_id=sid, agent_id="a1")
        call("subagent_stop", "subagent_stop", session_id=sid, agent_id="a1", cwd=str(repo))
        call("reconcile", "reconcile (no close)", session_id=sid, listed=["a1", "r1"])
        call("claim_notice", "claim_notice", session_id=sid)


def bench_close(repo: Path, root: Path, members: int, runs: int) -> None:
    """The `complete` that closes a wave, with every member in its own worktree: the close notice runs git for each."""
    worktrees = [root / f"wt{members}-{i}" for i in range(members)]
    for i, wt in enumerate(worktrees):
        run_git(repo, "worktree", "add", "-q", "-b", wt.name, str(wt))
        (wt / "src/cli/b.ts").write_text(f"stray {i}\n")
    for _ in range(runs):
        sid = str(uuid.uuid4())
        for i, wt in enumerate(worktrees):
            dispatch(sid, repo, f"a{i}", f"Owns: src/m{i}/**")
        for i, wt in enumerate(worktrees):
            call("subagent_stop", session_id=sid, agent_id=f"a{i}", cwd=str(wt))
        for i in range(members):
            label = f"complete, closes wave of {members}" if i == members - 1 else None
            call("complete", label, session_id=sid, agent_id=f"a{i}", reason="answer")


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        os.environ["LOOM_STATE"] = str(root / "state")
        repo = make_repo(root)
        bench_ops(repo)
        bench_close(repo, root, members=1, runs=RUNS)
        bench_close(repo, root, members=8, runs=10)
    print(f"{'op':34}{'runs':>5}{'median':>8}{'p90':>8}{'max':>8}  ms, budget {BUDGET_MS}; load {os.getloadavg()[0]:.1f}")
    for label, samples in times.items():
        p90 = statistics.quantiles(samples, n=10, method="inclusive")[-1]
        print(f"{label:34}{len(samples):5}{statistics.median(samples):8.0f}{p90:8.0f}{max(samples):8.0f}")


if __name__ == "__main__":
    main()
