"""Glob overlap in the PurePath.full_match dialect: `*` stays within a segment, `**` spans segments."""

import re
from pathlib import PurePosixPath

_WILD = re.compile(r"[*?\[\]]")


def matches(path: str, glob: str) -> bool:
    p = PurePosixPath(path)
    # A glob with no wildcard may name a directory (`Owns: src/board`), so it also covers what is below.
    return p.full_match(glob) or (not _WILD.search(glob) and p.full_match(glob + "/**"))


def _literal_ends(glob: str) -> tuple[str, str]:
    wild = [m.start() for m in _WILD.finditer(glob)]
    return glob[: wild[0]], glob[wild[-1] + 1 :]


def _deeper_than(head: str, glob: str) -> bool:
    # Without `**` every match of `glob` has as many segments as the glob itself.
    return "**" not in glob.split("/") and head.count("/") > glob.count("/")


def overlap(a: str, b: str, tracked: list[str]) -> bool:
    a_literal, b_literal = not _WILD.search(a), not _WILD.search(b)
    if a_literal and b_literal:
        return matches(a, b) or matches(b, a)
    if a_literal or b_literal:
        literal, glob = (a, b) if a_literal else (b, a)
        has_files_below = any(p.startswith(literal + "/") for p in tracked)
        if has_files_below:
            return overlap(literal + "/**", glob, tracked)
        if matches(literal, glob):
            return True
        # A new path without a suffix may be a directory; anything else is one file.
        is_new_directory = literal not in tracked and not PurePosixPath(literal).suffix
        return is_new_directory and overlap(literal + "/**", glob, tracked)
    if any(matches(p, a) and matches(p, b) for p in tracked):
        return True
    (head_a, tail_a), (head_b, tail_b) = _literal_ends(a), _literal_ends(b)
    if _deeper_than(head_a, b) or _deeper_than(head_b, a):
        return False
    # Catches files that do not exist yet: both literal heads and both literal tails must be compatible.
    heads_agree = head_a.startswith(head_b) or head_b.startswith(head_a)
    tails_agree = tail_a.endswith(tail_b) or tail_b.endswith(tail_a)
    return heads_agree and tails_agree


def first_overlap(globs_a: list[str], globs_b: list[str], tracked: list[str]) -> tuple[str, str] | None:
    return next(((a, b) for a in globs_a for b in globs_b if overlap(a, b, tracked)), None)
