import subprocess

from loom import git


def run(root, *args):
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True,
        capture_output=True,
    )


def test_digest_moves_on_uncommitted_edit_and_untracked_file_but_not_ignored(repo):
    d0 = git.tree_digest(str(repo))
    (repo / ".gitignore").write_text("build/\n")
    run(repo, "add", ".gitignore")
    run(repo, "commit", "-qm", "ignore")
    d1 = git.tree_digest(str(repo))
    (repo / "build").mkdir()
    (repo / "build/out.o").write_text("x")
    assert git.tree_digest(str(repo)) == d1
    (repo / "src/board/a.py").write_text("changed\n")
    d2 = git.tree_digest(str(repo))
    assert d2 != d1
    (repo / "new.txt").write_text("a")
    d3 = git.tree_digest(str(repo))
    (repo / "new.txt").write_text("b")
    assert len({d0, d1, d2, d3, git.tree_digest(str(repo))}) == 5


def test_digest_works_in_a_repo_with_no_commits(tmp_path):
    run(tmp_path, "init", "-q")
    (tmp_path / "staged").write_text("1")
    run(tmp_path, "add", "staged")
    (tmp_path / "loose").write_text("1")
    assert git.tracked_files(str(tmp_path)) == ["staged"]
    d = git.tree_digest(str(tmp_path))
    # A staged file is invisible to the untracked listing: only the empty-tree diff sees it.
    (tmp_path / "staged").write_text("2")
    d_staged = git.tree_digest(str(tmp_path))
    (tmp_path / "loose").write_text("2")
    assert None not in (d, d_staged)
    assert len({d, d_staged, git.tree_digest(str(tmp_path))}) == 3


def test_digest_is_none_when_git_fails(tmp_path):
    # A constant digest here would let the gate match two unreadable trees as equal.
    assert git.tree_digest(str(tmp_path)) is None


def test_worktree_changes_and_reachability(repo, tmp_path):
    wt = tmp_path / "wt"
    run(repo, "worktree", "add", "-q", "-b", "t1", str(wt))
    base = git.head(str(repo))
    (wt / "src/board/b.py").write_text("x")
    run(wt, "add", "-A")
    run(wt, "commit", "-qm", "b")
    (wt / "docs/x.md").write_text("dirty")
    assert sorted(git.changed_files(str(wt), base)) == ["docs/x.md", "src/board/b.py"]
    assert git.is_dirty(str(wt))
    assert git.reachable(str(repo), str(wt)) is False
    assert git.toplevel(str(wt / "src/board/b.py")) == str(wt.resolve())
    run(repo, "merge", "-q", "t1")
    assert git.reachable(str(repo), str(wt)) is True


def test_changed_files_lists_new_directory_contents_and_both_ends_of_a_rename(repo):
    (repo / "pkg").mkdir()
    (repo / "pkg/new.py").write_text("x")
    run(repo, "mv", "src/cli/b.ts", "src/cli/c.ts")
    assert sorted(git.changed_files(str(repo), None)) == ["pkg/new.py", "src/cli/b.ts", "src/cli/c.ts"]
    run(repo, "commit", "-qm", "move")
    assert "src/cli/b.ts" in git.changed_files(str(repo), "HEAD~1")
