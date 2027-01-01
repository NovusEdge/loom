from loom.git import tracked_files
from loom.overlap import first_overlap, overlap


def test_same_tree_different_extensions_do_not_overlap(repo):
    assert not overlap("src/**/*.py", "src/**/*.ts", tracked_files(str(repo)))


def test_directory_glob_overlaps_a_file_not_yet_created(repo):
    assert not (repo / "src/board/new.py").exists()
    assert overlap("src/board/**", "src/board/new.py", tracked_files(str(repo)))


def test_tracked_file_matching_both_is_an_overlap(repo):
    assert overlap("src/*/a.py", "**/board/*", tracked_files(str(repo)))


def test_markdown_everywhere_does_not_flag_code(repo):
    assert first_overlap(["**/*.md"], ["src/**/*.py", "src/cli/*.ts"], tracked_files(str(repo))) is None
    # A directory glob can hold markdown, so this pair is a real overlap.
    assert first_overlap(["**/*.md"], ["src/board/**"], tracked_files(str(repo))) is not None


def test_star_stays_in_one_segment(repo):
    assert not overlap("src/*", "src/board/a.py", tracked_files(str(repo)))


def test_bare_directory_overlaps_what_is_below_it(repo):
    tracked = tracked_files(str(repo))
    assert overlap("src/board", "src/board/new.py", tracked)
    assert overlap("src/**/*.py", "src/board", tracked)
    assert overlap("docs/notes", "docs/**/*.md", tracked)
    # A new file is not a directory, or every new path would collide with every `**/*.ext`.
    assert not overlap("src/new.py", "**/*.ts", tracked)
    assert not overlap("src/*", "src/board", tracked)


def test_fixed_depth_glob_cannot_reach_below_its_depth(repo):
    assert not overlap("src/*.py", "src/board/**", [])
    assert overlap("src/board/*.py", "src/board/**", [])
