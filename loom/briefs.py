"""Brief lines. Standard library only. brief_lines and normalise_path are copied from sundial's
mods/time-panel/hooks/spawn.py and widened to loom's keys; tests/test_briefs.py pins them to time-panel's fixture."""

import os
import re

KEYS = ("Owns", "Changes exports", "Reads", "Board", "Result file", "Deadline")
_FENCE = re.compile(r"^\s*(```|~~~)")
_KEY = re.compile(rf"^\s*({'|'.join(KEYS)}):\s*(.*?)\s*$")
_LOOSE = re.compile(rf"^\s*(?:[-*+]\s+)?(?:\*\*|__)?\s*({'|'.join(KEYS)})\s*(?:\*\*|__)?\s*:", re.I)


def _unfenced(prompt: str):
    fenced = False
    for line in prompt.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            yield line


def brief_lines(prompt: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in _unfenced(prompt):
        m = _KEY.match(line)
        if m and m[1] not in found:
            found[m[1]] = m[2]
    return found


def near_misses(prompt: str) -> list[str]:
    out = []
    for line in _unfenced(prompt):
        m = _KEY.match(line)
        if (m and m[2] == "") or (not m and _LOOSE.match(line)):
            out.append(line.strip())
    return out


def normalise_path(text: str) -> str | None:
    p = text.strip().strip("`").strip()
    if not p.startswith(("/", "~/")):
        return None
    p = os.path.expanduser(p)
    return os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p))


def _clean(v: str) -> str:
    return v.strip().strip("`").strip()


def split_globs(value: str) -> list[str]:
    out = []
    for raw in value.split(","):
        g = _clean(raw).removeprefix("./")
        if not g:
            continue
        if g.endswith("/"):
            # full_match is exact, so a bare "src/board/" would match no file inside it.
            g = g.rstrip("/") + "/**"
        out.append(g)
    return out


def split_names(value: str) -> list[str]:
    return [n for n in (_clean(r).removesuffix("()") for r in value.split(",")) if n]


def names_match(a: str, b: str) -> bool:
    a, b = _clean(a).removesuffix("()"), _clean(b).removesuffix("()")
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def board_on(value: str | None) -> bool:
    return _clean(value or "").lower() == "on"
