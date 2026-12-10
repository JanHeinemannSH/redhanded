import os
import subprocess

import pytest

from conftest import clean_env, delete, finishes, git, write
from redhanded import git as rgit
from redhanded.git import GitError, collect_changes, load_baseline, repo_root, resolve_base, save_baseline
from redhanded.testfiles import is_test_file, language_of


def head(repo):
    return git(repo, "rev-parse", "HEAD").strip()


def test_make_repo_creates_commit(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    assert subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo).returncode == 0


def test_make_repo_can_be_called_twice(make_repo):
    one = make_repo({"a.py": "x = 1\n"})
    two = make_repo({"b.py": "y = 1\n"})
    assert one != two


def test_repo_root(make_repo):
    repo = make_repo({"sub/a.py": "x = 1\n"})
    assert repo_root(repo / "sub") == repo.resolve()


def test_repo_root_outside_repo_raises(tmp_path):
    with pytest.raises(GitError, match="not a git repository"):
        repo_root(tmp_path)


def test_save_baseline_uses_head_when_clean(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    sha = save_baseline(repo)
    assert sha == head(repo)
    assert load_baseline(repo) == sha
    assert (repo / ".git" / "redhanded" / "baseline").read_text().strip() == sha


def test_save_baseline_captures_dirty_tree(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"a.py": "x = 2\n"})
    sha = save_baseline(repo)
    assert sha != head(repo)
    write(repo, {"a.py": "x = 2\ny = 3\n"})
    changes = collect_changes(repo, sha)
    assert len(changes) == 1
    assert changes[0].added == [(2, "y = 3")]
    assert changes[0].removed == []


def test_load_baseline_missing_returns_none(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    assert load_baseline(repo) is None


def test_resolve_base_precedence(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    assert resolve_base(repo, None) == "HEAD"
    write(repo, {"a.py": "x = 2\n"})
    sha = save_baseline(repo)
    assert resolve_base(repo, None) == sha
    assert resolve_base(repo, "main") == "main"


def test_collect_changes_modified_lines(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"a.py": "x = 2\n"})
    changes = collect_changes(repo, "HEAD")
    assert len(changes) == 1
    c = changes[0]
    assert c.status == "M"
    assert c.path == "a.py"
    assert c.removed == [(1, "x = 1")]
    assert c.added == [(1, "x = 2")]
    assert c.old_text == "x = 1\n"
    assert c.new_text == "x = 2\n"
    assert c.skipped_reason is None


def test_collect_changes_line_numbers_multiple_hunks(make_repo):
    old = "".join("line{}\n".format(i) for i in range(1, 21))
    repo = make_repo({"a.py": old})
    new = old.replace("line3\n", "LINE3\nextra\n").replace("line15\n", "")
    write(repo, {"a.py": new})
    c = collect_changes(repo, "HEAD")[0]
    assert c.removed == [(3, "line3"), (15, "line15")]
    assert c.added == [(3, "LINE3"), (4, "extra")]


def test_collect_changes_deleted_file(make_repo):
    repo = make_repo({"a.py": "x = 1\ny = 2\n"})
    delete(repo, "a.py")
    c = collect_changes(repo, "HEAD")[0]
    assert c.status == "D"
    assert c.path == "a.py"
    assert c.removed == [(1, "x = 1"), (2, "y = 2")]
    assert c.added == []
    assert c.old_text == "x = 1\ny = 2\n"
    assert c.new_text is None


def test_collect_changes_rename_is_R(make_repo):
    body = "def test_a():\n    assert 1 + 1 == 2\n"
    repo = make_repo({"tests/test_a.py": body})
    git(repo, "mv", "tests/test_a.py", "tests/test_b.py")
    changes = collect_changes(repo, "HEAD")
    assert len(changes) == 1
    assert changes[0].status == "R"
    assert changes[0].old_path == "tests/test_a.py"
    assert changes[0].path == "tests/test_b.py"
    assert changes[0].old_text == body
    assert changes[0].new_text == body


def test_collect_changes_includes_untracked(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"tests/test_new.py": "def test_x():\n    assert True\n"})
    changes = collect_changes(repo, "HEAD")
    assert len(changes) == 1
    c = changes[0]
    assert c.status == "A"
    assert c.path == "tests/test_new.py"
    assert c.old_path is None
    assert c.old_text is None
    assert c.added == [(1, "def test_x():"), (2, "    assert True")]
    assert c.removed == []


def test_untracked_at_baseline_ignored_if_unchanged(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"old_note.py": "keep = 1\n"})
    sha = save_baseline(repo)
    write(repo, {"tests/test_new.py": "def test_x():\n    assert True\n"})
    changes = collect_changes(repo, resolve_base(repo, None))
    assert resolve_base(repo, None) == sha
    assert [c.path for c in changes] == ["tests/test_new.py"]


def test_untracked_at_baseline_reported_if_changed(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"old_note.py": "keep = 1\n"})
    save_baseline(repo)
    write(repo, {"old_note.py": "keep = 1\nmore = 2\n"})
    changes = collect_changes(repo, resolve_base(repo, None))
    assert len(changes) == 1
    assert changes[0].path == "old_note.py"
    assert changes[0].status == "A"
    assert changes[0].added == [(1, "keep = 1"), (2, "more = 2")]


def test_untracked_record_not_used_for_explicit_ref(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"old_note.py": "keep = 1\n"})
    save_baseline(repo)
    changes = collect_changes(repo, "HEAD")
    assert [c.path for c in changes] == ["old_note.py"]


def test_own_output_files_skipped(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"redhanded.json": "{}\n", "redhanded.config.json": "{}\n", "b.py": "y = 1\n"})
    assert [c.path for c in collect_changes(repo, "HEAD")] == ["b.py"]
    git(repo, "add", "-f", "redhanded.json")
    assert [c.path for c in collect_changes(repo, "HEAD")] == ["b.py"]


def test_file_replaced_by_symlink_reported(make_repo):
    body = "def test_a():\n    assert 1 + 1 == 2\n"
    repo = make_repo({"tests/test_a.py": body, "other.py": "x = 1\n"})
    (repo / "tests" / "test_a.py").unlink()
    os.symlink("../other.py", str(repo / "tests" / "test_a.py"))
    write(repo, {"other.py": "x = 2\n"})
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    assert set(changes) == {"tests/test_a.py", "other.py"}
    c = changes["tests/test_a.py"]
    assert c.status == "D"
    assert c.removed == [(1, "def test_a():"), (2, "    assert 1 + 1 == 2")]
    assert c.old_text == body
    assert changes["other.py"].added == [(1, "x = 2")]


def test_symlink_replaced_by_file_reported(make_repo):
    repo = make_repo({"other.py": "x = 1\n"})
    os.symlink("other.py", str(repo / "link.py"))
    git(repo, "add", "link.py")
    git(repo, "commit", "-q", "-m", "link")
    (repo / "link.py").unlink()
    write(repo, {"link.py": "y = 1\n"})
    changes = collect_changes(repo, "HEAD")
    assert [(c.path, c.status, c.added) for c in changes] == [("link.py", "A", [(1, "y = 1")])]


def test_external_diff_config_ignored(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    git(repo, "config", "diff.external", "false")
    git(repo, "config", "diff.up.textconv", "tr a-z A-Z <")
    write(repo, {".gitattributes": "*.py diff=up\n", "a.py": "x = 2\n"})
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    assert changes["a.py"].added == [(1, "x = 2")]
    assert changes["a.py"].removed == [(1, "x = 1")]


def test_repo_root_missing_directory_raises(tmp_path):
    with pytest.raises(GitError, match="not a git repository"):
        repo_root(tmp_path / "does-not-exist")


def test_collect_changes_ignores_gitignored_untracked(make_repo):
    repo = make_repo({".gitignore": "out/\n", "a.py": "x = 1\n"})
    write(repo, {"out/x.txt": "junk\n"})
    assert collect_changes(repo, "HEAD") == []


def test_collect_changes_staged_new_file(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"b.py": "y = 1\n"})
    git(repo, "add", "b.py")
    changes = collect_changes(repo, "HEAD")
    assert [(c.path, c.status) for c in changes] == [("b.py", "A")]
    assert changes[0].added == [(1, "y = 1")]


def test_collect_changes_paths_with_spaces(make_repo):
    repo = make_repo({"my dir/a b.py": "x = 1\n"})
    write(repo, {"my dir/a b.py": "x = 2\n", "my dir/new file.py": "z = 1\n"})
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    assert set(changes) == {"my dir/a b.py", "my dir/new file.py"}
    assert changes["my dir/a b.py"].added == [(1, "x = 2")]


def test_collect_changes_no_trailing_newline(make_repo):
    repo = make_repo({"a.py": "x = 1"})
    write(repo, {"a.py": "x = 2"})
    c = collect_changes(repo, "HEAD")[0]
    assert c.removed == [(1, "x = 1")]
    assert c.added == [(1, "x = 2")]


def test_binary_and_large_files_skipped(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    (repo / "bin.dat").write_bytes(b"\x00\x01")
    (repo / "big.txt").write_text("a" * 1_100_000 + "\n", encoding="utf-8")
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    for name in ("bin.dat", "big.txt"):
        assert changes[name].skipped_reason
        assert changes[name].added == []
        assert changes[name].removed == []


def test_modified_binary_and_large_tracked_files_skipped(make_repo):
    repo = make_repo({"bin.dat": "text\n", "big.txt": "a" * 1_100_000 + "\n"})
    (repo / "bin.dat").write_bytes(b"\x00\x02")
    (repo / "big.txt").write_text("b" * 1_100_000 + "\n", encoding="utf-8")
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    for name in ("bin.dat", "big.txt"):
        assert changes[name].skipped_reason
        assert changes[name].added == []
        assert changes[name].removed == []


def test_deleted_large_file_skipped(make_repo):
    repo = make_repo({"big.txt": "a" * 1_100_000 + "\n"})
    delete(repo, "big.txt")
    c = collect_changes(repo, "HEAD")[0]
    assert c.status == "D"
    assert c.skipped_reason
    assert c.removed == []


def test_file_of_exactly_one_mb_is_not_skipped(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    (repo / "edge.txt").write_text("a" * (1_048_576 - 1) + "\n", encoding="utf-8")
    c = collect_changes(repo, "HEAD")[0]
    assert c.skipped_reason is None
    assert len(c.added) == 1


def test_no_commits_raises(tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True, env=clean_env())
    with pytest.raises(GitError, match="no commits"):
        save_baseline(repo)


def test_git_failure_raises_giterror(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    with pytest.raises(GitError):
        collect_changes(repo, "no-such-ref")


@pytest.mark.parametrize(
    "path,expected",
    [
        ("tests/test_x.py", True),
        ("src/x_test.py", True),
        ("src/app.py", False),
        ("web/a.spec.ts", True),
        ("web/__tests__/b.js", True),
        ("web/a.ts", False),
        ("dbt/tests/assert_x.sql", True),
        ("dbt/models/x.sql", False),
        ("src/test_helpers.py", True),
        ("conftest.py", True),
        ("pkg/conftest.py", True),
        ("test/helper.py", True),
        ("web/a.test.jsx", True),
        ("web/a.spec.mjs", True),
        ("web/a.test.css", False),
        ("web/a.test.json", False),
        ("tests/data.txt", False),
        ("src/contest.py", False),
        ("src/latest.py", False),
        ("test/cart.js", True),  # mocha, ava and node:test keep tests in test/
        ("tests/cart.ts", True),
        ("packages/web/test/unit/cart.mjs", True),
        ("src/testing/cart.js", False),
        ("src/contest.js", False),
        ("app/tests.py", True),  # Django
        ("app/mytests.py", False),
    ],
)
def test_is_test_file(path, expected):
    assert is_test_file(path) is expected


@pytest.mark.parametrize(
    "path,expected",
    [
        ("src/app.py", "python"),
        ("web/a.ts", "javascript"),
        ("web/a.jsx", "javascript"),
        ("web/a.mjs", "javascript"),
        ("README.md", None),
        ("models/x.sql", None),
    ],
)
def test_language_of_by_extension(path, expected, tmp_path):
    assert language_of(path, root=tmp_path) == expected


def test_language_of_dbt_project(make_repo, monkeypatch):
    repo = make_repo(
        {
            "dbt/dbt_project.yml": "name: x\n",
            "dbt/models/a.sql": "select 1\n",
            "dbt/models/schema.yml": "version: 2\n",
            "other/b.sql": "select 1\n",
        }
    )
    monkeypatch.chdir(repo)
    assert language_of("dbt/models/a.sql") == "dbt"
    assert language_of("dbt/models/schema.yml") == "dbt"
    assert language_of("other/b.sql") is None


def test_language_of_yml_with_models_key(make_repo, monkeypatch):
    repo = make_repo(
        {
            "x/schema.yml": "version: 2\nmodels:\n  - name: a\n",
            "x/other.yaml": "version: 2\nsources:\n  - name: a\n",
            "x/nested.yml": "top:\n  models:\n    - a\n",
        }
    )
    monkeypatch.chdir(repo)
    assert language_of("x/schema.yml") == "dbt"
    assert language_of("x/other.yaml") is None
    assert language_of("x/nested.yml") is None


def test_language_of_missing_or_unreadable_file_does_not_crash(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert language_of("gone/schema.yml") is None
    (tmp_path / "bad.yml").write_bytes(b"\xff\xfe\x00models:\n")
    assert language_of("bad.yml") is None
    (tmp_path / "adir.yml").mkdir()
    assert language_of("adir.yml") is None


def test_module_is_importable_as_git():
    assert rgit.GitError is GitError


# --- baseline history, refusal and forced resets ----------------------------------------------


def age_baseline(repo, sha, stamp="2020-01-01T00:00:00+00:00"):
    (repo / ".git" / "redhanded" / "baseline.log").write_text("{} {}\n".format(stamp, sha), encoding="utf-8")


def test_save_baseline_appends_to_the_log(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    first = save_baseline(repo)
    second = save_baseline(repo)
    lines = (repo / ".git" / "redhanded" / "baseline.log").read_text(encoding="utf-8").splitlines()
    assert [line.split()[1] for line in lines] == [first, second]
    assert "T" in lines[0].split()[0]  # ISO time


def test_no_refusal_without_a_baseline_or_with_a_clean_tree(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"a.py": "x = 2\n"})
    assert rgit.baseline_refusal(repo) is None
    save_baseline(repo)
    assert rgit.baseline_refusal(repo) is None


def test_refusal_names_the_old_baseline_when_the_tree_changed(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    first = save_baseline(repo)
    write(repo, {"a.py": "x = 2\n"})
    assert rgit.baseline_refusal(repo) == first
    write(repo, {"a.py": "x = 1\n"})
    assert rgit.baseline_refusal(repo) is None


def test_refusal_when_only_the_config_differs_from_its_snapshot(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    first = save_baseline(repo)
    write(repo, {"redhanded.config.json": '{"rules": {}}'})
    assert rgit.baseline_refusal(repo) == first


def test_no_refusal_for_an_old_baseline(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    age_baseline(repo, save_baseline(repo))
    write(repo, {"a.py": "x = 2\n"})
    assert rgit.baseline_refusal(repo) is None


def test_forced_save_records_a_sticky_reset(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    first = save_baseline(repo)
    write(repo, {"a.py": "x = 2\n"})
    second = save_baseline(repo, force=True)
    assert [(r.old, r.new) for r in rgit.load_recent_resets(repo)] == [(first, second)]
    save_baseline(repo)  # later saves never delete the record
    assert len(rgit.load_recent_resets(repo)) == 1
    line = (repo / ".git" / "redhanded" / "resets.log").read_text(encoding="utf-8").split()
    assert line[1:] == [first, second] and "T" in line[0]


def test_plain_save_and_first_save_record_no_reset(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    save_baseline(repo, force=True)  # nothing to replace
    save_baseline(repo)
    assert rgit.load_recent_resets(repo) == []


def test_old_resets_are_not_recent(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    first = save_baseline(repo)
    second = save_baseline(repo, force=True)
    (repo / ".git" / "redhanded" / "resets.log").write_text(
        "2020-01-01T00:00:00+00:00 {} {}\n".format(first, second), encoding="utf-8")
    assert rgit.load_recent_resets(repo) == []


def test_reset_keeps_the_previous_config_snapshot(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"redhanded.config.json": '{"rules": {}}'})
    save_baseline(repo)
    write(repo, {"redhanded.config.json": '{"rules": {"py-test-skipped": "off"}}'})
    save_baseline(repo, force=True)
    assert rgit.load_recent_resets(repo)[0].old_config == '{"rules": {}}'
    assert rgit.load_baseline_config(repo) == '{"rules": {"py-test-skipped": "off"}}'
    delete(repo, "redhanded.config.json")
    save_baseline(repo, force=True)
    assert rgit.load_recent_resets(repo)[1].old_config == '{"rules": {"py-test-skipped": "off"}}'


def test_read_at_returns_file_content_or_none(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    assert rgit.read_at(repo, "HEAD", "a.py") == "x = 1\n"
    assert rgit.read_at(repo, "HEAD", "missing.py") is None


def test_baseline_snapshots_the_config(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    assert rgit.load_baseline_config(repo) is None
    write(repo, {"redhanded.config.json": '{"rules": {}}'})
    save_baseline(repo)
    assert rgit.load_baseline_config(repo) == '{"rules": {}}'
    delete(repo, "redhanded.config.json")
    save_baseline(repo)
    assert rgit.load_baseline_config(repo) is None


def test_accept_config_writes_snapshot_and_log(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    save_baseline(repo)
    write(repo, {"redhanded.config.json": '{"rules": {}}'})
    sha1 = rgit.accept_config(repo)
    assert rgit.load_baseline_config(repo) == '{"rules": {}}'
    accepted = rgit.load_recent_accepted(repo)
    assert len(accepted) == 1 and accepted[0].sha1 == sha1
    assert rgit.baseline_refusal(repo) is None  # the config now matches its snapshot
    delete(repo, "redhanded.config.json")
    rgit.accept_config(repo)
    assert rgit.load_baseline_config(repo) == ""
    assert rgit.baseline_refusal(repo) is None


def test_accept_config_without_a_baseline_raises(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    with pytest.raises(GitError, match="baseline"):
        rgit.accept_config(repo)


def test_new_session_save_starts_a_fresh_window(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    save_baseline(repo)
    save_baseline(repo, force=True)
    rgit.accept_config(repo)
    assert len(rgit.load_recent_resets(repo)) == 1 and len(rgit.load_recent_accepted(repo)) == 1
    save_baseline(repo, new_session=True)
    assert rgit.load_recent_resets(repo) == [] and rgit.load_recent_accepted(repo) == []
    save_baseline(repo, force=True)
    assert len(rgit.load_recent_resets(repo)) == 1


def test_refusal_ignores_the_last_json_output(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    save_baseline(repo)
    write(repo, {"out/receipt.json": "{}\n"})
    assert rgit.baseline_refusal(repo) == load_baseline(repo)
    rgit.save_last_json(repo, "out/receipt.json")
    assert rgit.load_last_json(repo) == "out/receipt.json"
    assert rgit.baseline_refusal(repo) is None


# --- reading working-tree files safely ----------------------------------------------------------


def test_session_start_save_does_not_read_a_config_linked_to_a_fifo(make_repo, fifo_link):
    repo = make_repo({"a.py": "x = 1\n"})
    fifo_link(repo, "redhanded.config.json")
    done, sha = finishes(lambda: save_baseline(repo, new_session=True))
    assert done, "reading a FIFO blocked the baseline save"
    assert rgit.load_baseline_config(repo) is None


def test_read_regular_file_refuses_devices_fifos_and_large_files(tmp_path, fifo_link):
    from redhanded.git import read_regular_file

    (tmp_path / "ok.txt").write_text("a\r\nb\n", encoding="utf-8")
    os.symlink(str(tmp_path / "ok.txt"), str(tmp_path / "link.txt"))
    os.symlink("/dev/zero", str(tmp_path / "zero.txt"))
    fifo_link(tmp_path, "fifo.txt")
    (tmp_path / "big.txt").write_bytes(b"x" * (rgit.MAX_FILE_BYTES + 1))
    assert read_regular_file(tmp_path / "ok.txt") == "a\nb\n"
    assert read_regular_file(tmp_path / "link.txt") == "a\nb\n"  # a link to a regular file is fine
    done, results = finishes(lambda: [read_regular_file(tmp_path / n) for n in ("zero.txt", "fifo.txt", "big.txt", "gone.txt")])
    assert done and results == [None, None, None, None]


def test_worktree_files_lists_tracked_and_untracked_but_not_ignored(make_repo):
    from redhanded.git import worktree_files

    repo = make_repo({".gitignore": "env/\n", "a.py": "x = 1\n"})
    write(repo, {"b.py": "y = 2\n", "env/lib/c.py": "z = 3\n"})
    assert worktree_files(repo) == [".gitignore", "a.py", "b.py"]
