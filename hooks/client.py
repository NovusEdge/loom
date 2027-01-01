"""Mod client, standard library only, always exits 0. `client.py <op>` reads one JSON request on stdin and prints one reply."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # -I leaves the script's own tree off sys.path
from loom import board, state, stopgate, waves, writes  # noqa: E402

MODES = {**state.CLIENT_OPS, **waves.CLIENT_OPS, **stopgate.CLIENT_OPS, **writes.CLIENT_OPS, **board.CLIENT_OPS}


def main() -> int:
    op = sys.argv[1] if len(sys.argv) > 1 else ""
    sid = None
    try:
        req = json.loads(sys.stdin.read())
        sid = req.get("session_id")
        out = MODES[op](req)
    except Exception as e:
        state.log_error(e, op, sid if isinstance(sid, str) else None)
        out = {"ok": False, "error": True}
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
