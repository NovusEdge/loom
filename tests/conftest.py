import subprocess
import uuid

import pytest


@pytest.fixture
def state_root(tmp_path, monkeypatch):
    root = tmp_path / "state"
    monkeypatch.setenv("LOOM_STATE", str(root))
    return root


@pytest.fixture
def sid(state_root):
    return str(uuid.uuid4())


@pytest.fixture
def repo(tmp_path):
    """A git repo with one commit holding src/board/a.py, src/cli/b.ts, docs/x.md."""
    r = tmp_path / "repo"
    r.mkdir()
    git = lambda *a: subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    for p in ("src/board/a.py", "src/cli/b.ts", "docs/x.md"):
        (r / p).parent.mkdir(parents=True, exist_ok=True)
        (r / p).write_text(p + "\n")
    git("add", "-A")
    git("commit", "-qm", "init")
    return r
