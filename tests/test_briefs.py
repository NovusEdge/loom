import hashlib, json, os
from pathlib import Path, PurePosixPath
import pytest
from loom.briefs import brief_lines, near_misses, normalise_path, split_globs, names_match

FIX = Path(__file__).parent / "fixtures"
PIN = "4b860d7cfea3ca457e78d172462f90e7b15c7d9d4c5d5ae977c85523b7c5b342"
VECTORS = json.loads((FIX / "brief-vectors.json").read_text())
RAW = json.loads((FIX / "brief-raw.json").read_text())

def test_copied_fixture_matches_pin_and_raw_table_covers_it():
    assert hashlib.sha256((FIX / "brief-vectors.json").read_bytes()).hexdigest() == PIN
    assert sorted(RAW) == sorted(v["name"] for v in VECTORS)

def test_sundial_fixture_has_not_drifted():
    theirs = Path(os.environ.get("SUNDIAL_ROOT", "~/Projects/sundial")).expanduser() / "tests/fixtures/brief-vectors.json"
    if not theirs.exists():
        pytest.skip("no sundial checkout")
    assert hashlib.sha256(theirs.read_bytes()).hexdigest() == PIN, "sundial's brief fixture changed: re-read its reader, then re-copy and re-pin"

@pytest.mark.parametrize("v", VECTORS, ids=lambda v: v["name"])
def test_shared_keys_read_like_time_panel(v, tmp_path, monkeypatch):
    home = os.path.realpath(tmp_path)
    monkeypatch.setenv("HOME", home)
    keys = brief_lines(v["prompt"])
    for k in ("Deadline", "Result file"):
        assert keys.get(k) == RAW[v["name"]][k]
    expected = v["result_file"].replace("$HOME", home) if v["result_file"] else None
    got = normalise_path(keys["Result file"]) if "Result file" in keys else None
    assert got == expected

def test_loom_keys_first_wins_and_fences_hide_them():
    prompt = "Owns: src/a/**\n```\nOwns: src/b/**\nReads: x\n```\nOwns: src/c/**\nChanges exports: `briefs.parse()`, State.wave\n"
    keys = brief_lines(prompt)
    assert keys["Owns"] == "src/a/**" and "Reads" not in keys
    assert keys["Changes exports"] == "`briefs.parse()`, State.wave"

@pytest.mark.parametrize("line", ["- Owns: src/**", "**Owns:** src/**", "owns: src/**", "Owns:", "* Result file: ~/r.md", "__Board__: on"])
def test_near_miss_lines_are_reported(line):
    assert near_misses(f"Task.\n{line}\nMore.") == [line.strip()]

def test_valid_lines_are_not_near_misses():
    assert near_misses("Owns: src/**\nBoard: on\nOwnership is shared: not a key\n```\n- Owns: x\n```") == []

def test_glob_values_are_normalised():
    assert split_globs("`./src/board/`, tests/test_board.py ,, src/**/*.py") == ["src/board/**", "tests/test_board.py", "src/**/*.py"]

@pytest.mark.parametrize("value", ["`./src/board/`", "./src/board/", "`src/board/`", "`./src/board/**`"])
def test_directory_spellings_own_files_below_them(value):
    [glob] = split_globs(value)
    assert PurePosixPath("src/board/sub/x.py").full_match(glob)

def test_name_matching_uses_dotted_suffix():
    assert names_match("parse", "briefs.parse")
    assert names_match("briefs.parse()", "`briefs.parse`")
    assert not names_match("rse", "briefs.parse")
    assert not names_match("briefs.parse", "other.parse")
