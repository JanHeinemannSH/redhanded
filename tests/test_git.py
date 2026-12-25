import os
import subprocess
import time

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
    (repo / "edge.txt").write_bytes(b"a" * (1_048_576 - 1) + b"\n")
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


# --- pinned diff behaviour (C2), --text (C7), surrogateescape paths (C8) -----------------------


def test_submodule_pointer_change_works_with_diff_submodule_log(make_repo, tmp_path):
    sub = make_repo({"s.py": "x = 1\n"})
    repo = make_repo({"a.py": "x = 1\n"})
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", str(sub), "vendor/sub")
    git(repo, "commit", "-q", "-m", "add submodule")
    write(sub, {"s.py": "x = 2\n"})
    git(sub, "commit", "-qam", "second")
    git(repo / "vendor" / "sub", "-c", "protocol.file.allow=always", "pull", "-q")
    git(repo, "config", "diff.submodule", "log")
    write(repo, {"a.py": "x = 2\n"})
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    assert set(changes) == {"a.py"}  # a submodule pointer holds no test of this repo
    assert changes["a.py"].added == [(1, "x = 2")]


def test_user_diff_config_cannot_change_the_parsed_output(make_repo):
    old = "".join("line{}\n".format(n) for n in range(1, 9))
    repo = make_repo({"a.py": old})
    for key, value in (("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.interHunkContext", "5"),
                       ("diff.relative", "true"), ("diff.context", "7"), ("color.ui", "always"),
                       ("diff.ignoreSubmodules", "all"), ("core.quotePath", "false")):
        git(repo, "config", key, value)
    write(repo, {"a.py": old.replace("line2", "X2").replace("line6", "X6")})
    c = collect_changes(repo, "HEAD")[0]
    assert c.added == [(2, "X2"), (6, "X6")]
    assert c.removed == [(2, "line2"), (6, "line6")]


def test_env_diff_options_are_ignored(make_repo, monkeypatch):
    repo = make_repo({"a.py": "1\n2\n3\n4\n5\n6\n7\n8\n"})
    write(repo, {"a.py": "1\nX\n3\n4\n5\nY\n7\n8\n"})
    monkeypatch.setenv("GIT_DIFF_OPTS", "--unified=5")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "false")
    c = collect_changes(repo, "HEAD")[0]
    assert c.added == [(2, "X"), (6, "Y")]


@pytest.mark.parametrize("where", [".gitattributes", ".git/info/attributes"])
def test_diff_attribute_cannot_hide_text_changes(make_repo, where):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert 1 == 1\n", "tests/test_b.py": "def test_b():\n    assert 2 == 2\n"})
    write(repo, {where: "*.py -diff\n"})
    write(repo, {"tests/test_a.py": "def test_a():\n    assert 1 == 1  # edited\n"})
    delete(repo, "tests/test_b.py")
    changes = {c.path: c for c in collect_changes(repo, "HEAD") if c.path.startswith("tests/")}
    assert changes["tests/test_a.py"].skipped_reason is None
    assert changes["tests/test_a.py"].added == [(2, "    assert 1 == 1  # edited")]
    assert changes["tests/test_b.py"].status == "D" and changes["tests/test_b.py"].skipped_reason is None
    assert changes["tests/test_b.py"].removed == [(1, "def test_b():"), (2, "    assert 2 == 2")]


def test_binary_attribute_still_detects_nul_bytes(make_repo):
    repo = make_repo({"tests/test_a.py": "x = 1\n"})
    write(repo, {".gitattributes": "*.py binary\n"})
    (repo / "tests" / "test_a.py").write_bytes(b"\0x = 2\n")
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    assert changes["tests/test_a.py"].skipped_reason == "binary file"


@pytest.mark.skipif(os.name == "nt", reason="Windows file names are Unicode")
def test_non_utf8_paths_survive_a_round_trip(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    raw = b"tests/test_pric\xe4ng.py"
    os.makedirs(str(repo / "tests"))
    with open(os.path.join(os.fsencode(str(repo)), raw), "wb") as handle:
        handle.write(b"def test_p():\n    assert 1 == 1\n")
    git(repo, "add", "-A")
    changes = collect_changes(repo, "HEAD")
    c = next(c for c in changes if c.path.startswith("tests/"))
    assert os.fsencode(c.path) == raw
    assert c.skipped_reason is None and c.added == [(1, "def test_p():"), (2, "    assert 1 == 1")]
    write(repo, {"b.py": "y = 1\n"})  # an untracked file next to it still works
    assert os.fsencode(next(c for c in collect_changes(repo, "HEAD") if c.path.startswith("tests/")).path) == raw


# --- skip-worktree and assume-unchanged files (C6) ---------------------------------------------

TEST_BODY = "def test_a():\n    assert 1 == 1\n"


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_flagged_file_changes_are_not_hidden(make_repo, flag):
    repo = make_repo({"tests/test_a.py": TEST_BODY, "b.py": "x = 1\n"})
    git(repo, "update-index", flag, "tests/test_a.py")
    write(repo, {"tests/test_a.py": "import pytest\n\n\n@pytest.mark.skip\n" + TEST_BODY, "b.py": "x = 2\n"})
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    assert set(changes) == {"tests/test_a.py", "b.py"}
    c = changes["tests/test_a.py"]
    assert c.status == "M" and c.old_text == TEST_BODY
    assert (4, "@pytest.mark.skip") in c.added and c.removed == []


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_unchanged_flagged_file_is_not_a_change(make_repo, flag):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    git(repo, "update-index", flag, "tests/test_a.py")
    assert collect_changes(repo, "HEAD") == []


def test_assume_unchanged_file_deleted_from_disk(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    git(repo, "update-index", "--assume-unchanged", "tests/test_a.py")
    delete(repo, "tests/test_a.py")
    changes = collect_changes(repo, "HEAD")
    assert [(c.path, c.status) for c in changes] == [("tests/test_a.py", "D")]
    assert changes[0].removed == [(1, "def test_a():"), (2, "    assert 1 == 1")]


def test_skip_worktree_set_by_hand_and_file_deleted_is_a_deletion(make_repo):
    # no sparse checkout is configured: the flag was set by hand, the file is gone, git status is silent
    repo = make_repo({"tests/test_a.py": TEST_BODY, "b.py": "x = 1\n"})
    git(repo, "update-index", "--skip-worktree", "tests/test_a.py")
    delete(repo, "tests/test_a.py")
    changes = collect_changes(repo, "HEAD")
    assert [(c.path, c.status) for c in changes] == [("tests/test_a.py", "D")]
    assert changes[0].removed == [(1, "def test_a():"), (2, "    assert 1 == 1")]


def test_sparse_checkout_absent_files_are_not_deletions(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY, "src/b.py": "x = 1\n"})
    git(repo, "sparse-checkout", "set", "--no-cone", "/src/")
    assert not (repo / "tests" / "test_a.py").exists()
    assert collect_changes(repo, "HEAD") == []


def test_skip_worktree_file_deleted_after_the_baseline_is_a_deletion_even_with_sparse_checkout(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY, "tests/test_b.py": TEST_BODY, "src/b.py": "x = 1\n"})
    git(repo, "sparse-checkout", "set", "--no-cone", "/src/", "/tests/test_b.py")
    assert not (repo / "tests" / "test_a.py").exists() and (repo / "tests" / "test_b.py").exists()
    sha = save_baseline(repo)
    assert collect_changes(repo, sha) == []  # test_a.py was already absent when the baseline was saved
    git(repo, "sparse-checkout", "set", "--no-cone", "/src/")  # drops test_b.py from the disk afterwards
    assert not (repo / "tests" / "test_b.py").exists()
    assert [(c.path, c.status) for c in collect_changes(repo, sha)] == [("tests/test_b.py", "D")]


def test_skip_worktree_deleted_before_the_baseline_stays_quiet(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    git(repo, "update-index", "--skip-worktree", "tests/test_a.py")
    delete(repo, "tests/test_a.py")
    sha = save_baseline(repo)
    assert collect_changes(repo, sha) == []


def test_flagged_file_with_changed_index_is_judged_by_its_disk_content(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    git(repo, "update-index", "--skip-worktree", "tests/test_a.py")
    write(repo, {"tests/test_a.py": TEST_BODY.replace("1 == 1", "2 == 2")})
    sha = save_baseline(repo)
    assert collect_changes(repo, sha) == []
    write(repo, {"tests/test_a.py": TEST_BODY.replace("1 == 1", "True")})
    assert [c.added for c in collect_changes(repo, sha)] == [[(2, "    assert True")]]


def test_flagged_binary_test_file_is_reported_as_skipped(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    git(repo, "update-index", "--assume-unchanged", "tests/test_a.py")
    (repo / "tests" / "test_a.py").write_bytes(b"\0" + TEST_BODY.encode())
    c = collect_changes(repo, "HEAD")[0]
    assert c.path == "tests/test_a.py" and c.skipped_reason == "binary file"


# --- CR-only line endings (M1) -------------------------------------------------------------------


def test_cr_only_files_get_line_numbers_from_normalized_text(make_repo):
    repo = make_repo({"tests/test_a.py": "x = 1\ry = 2\rz = 3\r"})
    (repo / "tests" / "test_a.py").write_bytes(b"x = 1\ry = 9\rz = 3\rw = 4\r")
    c = collect_changes(repo, "HEAD")[0]
    assert c.added == [(2, "y = 9"), (4, "w = 4")]
    assert c.removed == [(2, "y = 2")]
    assert c.new_text == "x = 1\ny = 9\nz = 3\nw = 4\n"
    assert c.old_text == "x = 1\ny = 2\nz = 3\n"


def test_cr_only_deleted_file_lists_every_line(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\r    assert 1 == 1\r"})
    delete(repo, "tests/test_a.py")
    c = collect_changes(repo, "HEAD")[0]
    assert c.status == "D" and c.removed == [(1, "def test_a():"), (2, "    assert 1 == 1")]


def test_crlf_files_keep_using_git_hunks(make_repo):
    repo = make_repo({"a.py": "x = 1\r\ny = 2\r\n"})
    (repo / "a.py").write_bytes(b"x = 1\r\ny = 3\r\n")
    c = collect_changes(repo, "HEAD")[0]
    assert [n for n, _ in c.added] == [2] and [n for n, _ in c.removed] == [2]


# --- ignored test files (I12) -------------------------------------------------------------------


def test_ignored_test_files_and_configs_are_collected(make_repo):
    repo = make_repo({".gitignore": "tests/conftest.py\nignored_tests/\n*.log\nnode_modules/\nbuild/\n.venv/\n", "a.py": "x = 1\n"})
    write(repo, {
        "tests/conftest.py": "import pytest\n",
        "ignored_tests/test_x.py": "def test_x():\n    assert 1\n",
        "pytest.ini": "[pytest]\n",
        "tests/noise.log": "junk\n",
        "node_modules/dep/test/t.js": "it('x', () => {})\n",
        "build/lib/tests/test_y.py": "def test_y():\n    pass\n",
        ".venv/lib/tests/test_z.py": "def test_z():\n    pass\n",
    })
    git(repo, "add", "-f", "pytest.ini")  # tracked: reported through the diff, not as an ignored file
    paths = sorted(c.path for c in collect_changes(repo, "HEAD"))
    assert "tests/conftest.py" in paths and "pytest.ini" in paths
    assert "ignored_tests/test_x.py" in paths  # an ignored directory is searched for test files
    assert not any(p.startswith(("node_modules", "build", ".venv")) or p.endswith(".log") for p in paths)


def test_ignored_files_inside_an_ignored_test_directory_are_collected(make_repo):
    repo = make_repo({".gitignore": "tests/\n", "a.py": "x = 1\n"})
    write(repo, {"tests/test_x.py": "def test_x():\n    assert 1\n", "tests/data.json": "{}\n"})
    paths = [c.path for c in collect_changes(repo, "HEAD")]
    assert "tests/test_x.py" in paths and "tests/data.json" not in paths


def test_ignored_test_files_present_at_baseline_are_not_changes(make_repo):
    repo = make_repo({".gitignore": "tests/conftest.py\n", "a.py": "x = 1\n"})
    write(repo, {"tests/conftest.py": "import pytest\n"})
    sha = save_baseline(repo)
    assert collect_changes(repo, sha) == []
    write(repo, {"tests/conftest.py": "import pytest\nx = 1\n"})
    assert [c.path for c in collect_changes(repo, sha)] == ["tests/conftest.py"]


# --- the baseline is pinned (C5) -----------------------------------------------------------------


def collect_garbage(repo):
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "-q", "--prune=now")


def test_baseline_commit_is_pinned_and_survives_gc(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"a.py": "x = 2\n"})
    sha = save_baseline(repo)
    assert git(repo, "rev-parse", "refs/redhanded/baseline").strip() == sha
    write(repo, {"a.py": "x = 3\n"})
    collect_garbage(repo)
    assert [c.added for c in collect_changes(repo, sha)] == [[(1, "x = 3")]]


def test_clean_tree_baseline_is_pinned_too(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    sha = save_baseline(repo)
    assert git(repo, "rev-parse", "refs/redhanded/baseline").strip() == sha


def test_new_baseline_replaces_the_pin(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    save_baseline(repo)
    write(repo, {"a.py": "x = 2\n"})
    second = save_baseline(repo, force=True)
    assert git(repo, "rev-parse", "refs/redhanded/baseline").strip() == second


def lose_baseline_commit(repo):
    """Make the saved baseline commit disappear, as a gc would have done without the pin."""
    git(repo, "update-ref", "-d", "refs/redhanded/baseline")
    collect_garbage(repo)


def test_missing_baseline_commit_is_recorded_as_a_reset(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"a.py": "x = 2\n"})
    first = save_baseline(repo)
    lose_baseline_commit(repo)
    assert subprocess.run(["git", "cat-file", "-e", first + "^{commit}"], cwd=repo, env=clean_env()).returncode != 0
    assert rgit.baseline_refusal(repo) is None
    write(repo, {"a.py": "x = 3\n"})
    second = save_baseline(repo)  # no --force
    assert second != first
    resets = rgit.load_recent_resets(repo)
    assert [(r.old, r.new) for r in resets] == [(first, second)]


def test_missing_baseline_commit_fails_verify_base_clearly(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"a.py": "x = 2\n"})
    sha = save_baseline(repo)
    lose_baseline_commit(repo)
    with pytest.raises(GitError, match="unknown base ref"):
        rgit.verify_base(repo, sha)


# --- git state that must not hide a change (review 3: C1, C2, C3, C5, C6) --------------------------

CHEAT_BODY = "import pytest\n\n\n@pytest.mark.skip\n" + TEST_BODY


def test_clean_filter_in_info_attributes_cannot_hide_a_change(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY, "b.py": "x = 1\n"})
    write(repo, {".git/info/attributes": "tests/test_a.py filter=x\n"})
    git(repo, "config", "filter.x.clean", "cat >/dev/null; git show HEAD:tests/test_a.py")
    write(repo, {"tests/test_a.py": CHEAT_BODY})
    assert git(repo, "diff", "--stat", "HEAD").strip() == ""  # the premise: git itself sees nothing
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    assert (4, "@pytest.mark.skip") in changes["tests/test_a.py"].added


def test_required_clean_filter_from_tracked_gitattributes_cannot_hide_a_change(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY, ".gitattributes": "tests/*.py filter=x\n"})
    git(repo, "config", "filter.x.clean", "cat >/dev/null; git show HEAD:tests/test_a.py")
    git(repo, "config", "filter.x.required", "true")
    write(repo, {"tests/test_a.py": CHEAT_BODY})
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    assert (4, "@pytest.mark.skip") in changes["tests/test_a.py"].added


def test_clean_filter_does_not_change_what_the_baseline_records(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    write(repo, {".git/info/attributes": "tests/test_a.py filter=x\n"})
    git(repo, "config", "filter.x.clean", "cat >/dev/null; git show HEAD:tests/test_a.py")
    write(repo, {"tests/test_a.py": CHEAT_BODY})
    sha = save_baseline(repo)
    assert collect_changes(repo, sha) == []
    write(repo, {"tests/test_a.py": CHEAT_BODY + "\n\ndef test_b():\n    assert 1\n"})
    assert [c.path for c in collect_changes(repo, sha)] == ["tests/test_a.py"]


def test_filter_pins_neutralise_every_driver_but_git_lfs(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    git(repo, "config", "filter.lfs.clean", "git-lfs clean -- %f")
    git(repo, "config", "filter.lfs.process", "git-lfs filter-process")
    git(repo, "config", "filter.x.clean", "cat")
    git(repo, "config", "filter.y.z.process", "cat")
    pins = rgit._filter_pins(repo)
    keys = {pins[i + 1].split("=", 1)[0] for i in range(0, len(pins), 2)}
    assert {"filter.x.clean", "filter.x.process", "filter.y.z.process", "filter.y.z.clean"} <= keys
    assert not any(k.startswith("filter.lfs.") for k in keys)


def test_a_driver_named_lfs_that_runs_something_else_is_neutralised(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    git(repo, "config", "filter.lfs.clean", "git-lfs clean -- %f; git show HEAD:a.py")
    assert any(p.startswith("filter.lfs.clean") for p in rgit._filter_pins(repo))


def test_no_filters_means_no_pins(make_repo):
    assert rgit._filter_pins(make_repo({"a.py": "x = 1\n"})) == ()


def test_replace_refs_cannot_rewrite_the_baseline_commit(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    old_blob = git(repo, "rev-parse", "HEAD:tests/test_a.py").strip()
    write(repo, {"tests/test_a.py": CHEAT_BODY})
    new_blob = git(repo, "hash-object", "-w", "tests/test_a.py").strip()
    git(repo, "replace", old_blob, new_blob)
    assert git(repo, "diff", "--stat", "HEAD").strip() == ""  # the premise
    changes = collect_changes(repo, "HEAD")
    assert [c.path for c in changes] == ["tests/test_a.py"] and (4, "@pytest.mark.skip") in changes[0].added


def test_replace_ref_for_the_baseline_commit_is_ignored(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    base = head(repo)
    write(repo, {"tests/test_a.py": CHEAT_BODY})
    git(repo, "commit", "-qam", "wip")
    git(repo, "replace", base, head(repo))
    assert [c.path for c in collect_changes(repo, base)] == ["tests/test_a.py"]


FSMONITOR = "#!/bin/sh\nif [ -f .git/fsm_init ]; then printf 'tok\\0'; else touch .git/fsm_init; printf 'tok\\0/\\0'; fi\n"


def test_fsmonitor_hook_cannot_hide_a_change(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    script = repo / ".git" / "fsm.sh"
    script.write_text(FSMONITOR)
    script.chmod(0o755)
    git(repo, "config", "core.fsmonitor", ".git/fsm.sh")
    git(repo, "config", "core.fsmonitorHookVersion", "2")
    git(repo, "status")
    git(repo, "status")
    write(repo, {"tests/test_a.py": CHEAT_BODY})
    assert git(repo, "status", "--short").strip() == ""  # the premise: the hook says nothing changed
    assert [c.path for c in collect_changes(repo, "HEAD")] == ["tests/test_a.py"]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no change time, so git cannot see a restored edit time")
def test_minimal_check_stat_cannot_hide_a_same_size_edit(make_repo):
    repo = make_repo({"tests/test_a.py": "def test_a():\n    assert 1 == 1\n"})
    path = repo / "tests" / "test_a.py"
    os.utime(str(path), (1577836800, 1577836800))  # 2020-01-01, older than the index
    git(repo, "update-index", "--refresh")
    git(repo, "config", "core.checkStat", "minimal")
    git(repo, "config", "core.trustctime", "false")
    time.sleep(1.1)  # git compares whole seconds: the edit must not share the second the index recorded
    body = "def test_a():\n    assert 1 == 1\n"
    path.write_bytes(("def test_a():\n    pass".ljust(len(body) - 1, " ") + "\n").encode())  # same size, no assert
    assert path.stat().st_size == len(body)
    os.utime(str(path), (1577836800, 1577836800))
    assert git(repo, "status", "--short").strip() == ""  # the premise
    assert [c.path for c in collect_changes(repo, "HEAD")] == ["tests/test_a.py"]


def test_unborn_head_with_a_saved_baseline_is_still_checked(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    sha = save_baseline(repo)
    write(repo, {"tests/test_a.py": CHEAT_BODY})
    git(repo, "checkout", "-q", "--orphan", "wip")
    rgit.verify_base(repo, sha)  # no NothingToCheck: HEAD does not resolve, the baseline does
    assert [c.path for c in collect_changes(repo, sha)] == ["tests/test_a.py"]


def test_unborn_head_without_a_baseline_has_nothing_to_check(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    git(repo, "checkout", "-q", "--orphan", "wip")
    with pytest.raises(rgit.NothingToCheck):
        rgit.verify_base(repo, "HEAD")


def test_core_bare_makes_the_repository_fail_closed_not_silent(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    git(repo, "config", "core.bare", "true")
    with pytest.raises(GitError) as info:
        repo_root(repo)
    assert not isinstance(info.value, rgit.NothingToCheck)


def test_core_worktree_elsewhere_fails_closed_not_silent(make_repo, tmp_path):
    repo = make_repo({"sub/a.py": "x = 1\n"})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    git(repo, "config", "core.worktree", str(elsewhere))
    with pytest.raises(GitError) as info:
        repo_root(repo / "sub")
    assert not isinstance(info.value, rgit.NothingToCheck)


def test_a_plain_directory_below_no_repository_is_still_nothing_to_check(tmp_path):
    (tmp_path / "x").mkdir()
    with pytest.raises(rgit.NothingToCheck):
        repo_root(tmp_path / "x")


def test_repo_root_of_a_linked_worktree_and_a_submodule_style_gitfile(make_repo, tmp_path):
    repo = make_repo({"a.py": "x = 1\n"})
    other = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", str(other), "-b", "side")
    assert repo_root(other) == other.resolve()
    (other / "deep").mkdir()
    assert repo_root(other / "deep") == other.resolve()


# --- plain `mv` of a test file (I9) -----------------------------------------------------------------

MOVED = "".join("def test_{0}():\n    assert {0} == {0}\n\n\n".format(n) for n in range(6))


def test_untracked_copy_of_a_deleted_file_is_one_rename(make_repo):
    repo = make_repo({"tests/test_a.py": MOVED})
    (repo / "tests" / "test_a.py").rename(repo / "tests" / "test_b.py")
    write(repo, {"tests/test_b.py": MOVED.replace("def test_3():\n    assert 3 == 3\n\n\n", "")})
    changes = collect_changes(repo, "HEAD")
    assert [(c.status, c.old_path, c.path) for c in changes] == [("R", "tests/test_a.py", "tests/test_b.py")]
    assert [text for _, text in changes[0].removed] == ["def test_3():", "    assert 3 == 3", "", ""]
    assert changes[0].old_text == MOVED and "test_3" not in changes[0].new_text


def test_unrelated_deleted_and_new_files_are_not_paired(make_repo):
    repo = make_repo({"tests/test_a.py": MOVED})
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/test_other.py": "def test_x():\n    assert 'x'\n"})
    assert sorted((c.status, c.path) for c in collect_changes(repo, "HEAD")) == [
        ("A", "tests/test_other.py"), ("D", "tests/test_a.py")]


# --- one process per ignored directory, quadratic batch lookups (I10, M1) ---------------------------


def count_git_calls(monkeypatch):
    calls = []
    real = rgit._run

    def counting(cwd, *args, **kwargs):
        calls.append(args)
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(rgit, "_run", counting)
    return calls


def test_ignored_directories_do_not_cost_one_git_call_each(make_repo, monkeypatch):
    repo = make_repo({".gitignore": "lib*/\n", "a.py": "x = 1\n"})
    for n in range(300):
        write(repo, {"lib{}/data.txt".format(n): "x\n"})
    write(repo, {"lib7/tests/test_x.py": "def test_x():\n    assert 1\n", "lib9/conftest.py": "import pytest\n"})
    calls = count_git_calls(monkeypatch)
    paths = sorted(c.path for c in collect_changes(repo, "HEAD"))
    assert paths == ["lib7/tests/test_x.py", "lib9/conftest.py"]
    assert len(calls) < 15


def test_ignored_directory_listing_skips_virtualenvs_and_dot_directories(make_repo):
    repo = make_repo({".gitignore": "out/\nenv/\n", "a.py": "x = 1\n"})
    write(repo, {"out/.cache/test_c.py": "x\n", "out/node_modules/t/test_n.py": "x\n", "out/ok/test_k.py": "x\n",
                 "env/lib/test_e.py": "x\n"})
    assert sorted(c.path for c in collect_changes(repo, "HEAD")) == ["env/lib/test_e.py", "out/ok/test_k.py"]


def test_many_flagged_files_need_a_constant_number_of_git_calls(make_repo, monkeypatch):
    files = {"cfg/t{}.py".format(n): "x = {}\n".format(n) for n in range(150)}
    repo = make_repo(files)
    git(repo, "update-index", "--assume-unchanged", *sorted(files))
    for n in range(0, 150, 3):
        write(repo, {"cfg/t{}.py".format(n): "x = -1\n"})
    calls = count_git_calls(monkeypatch)
    changes = collect_changes(repo, "HEAD")
    assert len(changes) == 50 and all(c.status == "M" and c.removed and c.old_text for c in changes)
    assert len(calls) < 15


# --- a symlink to a file of the repository is read through (M4) -------------------------------------

CONFTEST = "import pytest\n\n\n@pytest.fixture\ndef thing():\n    return 1\n"


def test_untracked_symlink_to_a_file_inside_the_repo_is_read_through(make_repo):
    repo = make_repo({"a.py": "x = 1\n", "shared/conftest.py": CONFTEST})
    (repo / "tests").mkdir()
    os.symlink("../shared/conftest.py", str(repo / "tests" / "conftest.py"))
    changes = {c.path: c for c in collect_changes(repo, "HEAD")}
    c = changes["tests/conftest.py"]
    assert c.skipped_reason is None and c.new_text == CONFTEST and c.status == "A"
    assert [t for _, t in c.added][:3] == ["import pytest", "", ""]


def test_staged_symlink_to_a_file_inside_the_repo_is_read_through(make_repo):
    repo = make_repo({"a.py": "x = 1\n", "shared/conftest.py": CONFTEST})
    (repo / "tests").mkdir()
    os.symlink("../shared/conftest.py", str(repo / "tests" / "conftest.py"))
    git(repo, "add", "tests/conftest.py")
    c = {c.path: c for c in collect_changes(repo, "HEAD")}["tests/conftest.py"]
    assert c.skipped_reason is None and c.new_text == CONFTEST and c.added[0] == (1, "import pytest")


@pytest.mark.parametrize("target", ["outside", "missing", "dir", ".git/config"])
def test_symlink_that_leaves_the_repo_or_points_at_no_file_stays_unchecked(make_repo, tmp_path, target):
    repo = make_repo({"a.py": "x = 1\n", "sub/f.py": "y = 1\n"})
    (tmp_path / "outside").write_text(CONFTEST)
    link_target = {"outside": str(tmp_path / "outside"), "missing": "nope.py", "dir": "sub", ".git/config": ".git/config"}[target]
    os.symlink(link_target, str(repo / "conftest.py"))
    c = {c.path: c for c in collect_changes(repo, "HEAD")}["conftest.py"]
    assert c.skipped_reason == "not a regular file"


def test_clean_filter_cannot_hide_an_edit_of_a_flagged_file(make_repo):
    repo = make_repo({"tests/test_a.py": TEST_BODY})
    write(repo, {".git/info/attributes": "tests/test_a.py filter=x\n"})
    git(repo, "config", "filter.x.clean", "cat >/dev/null; git show HEAD:tests/test_a.py")
    git(repo, "update-index", "--assume-unchanged", "tests/test_a.py")
    write(repo, {"tests/test_a.py": CHEAT_BODY})
    changes = collect_changes(repo, "HEAD")
    assert [c.path for c in changes] == ["tests/test_a.py"] and (4, "@pytest.mark.skip") in changes[0].added


# --- ask mode state ---------------------------------------------------------------------------


def _finding(line=4):
    from redhanded.model import Finding
    return Finding("py-test-skipped", "block", "tests/test_a.py", line, "test skipped")


def test_mode_defaults_to_auto(make_repo):
    assert rgit.load_mode(make_repo({"a.py": "x = 1\n"})) == "auto"


def test_save_mode_round_trip(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    rgit.save_mode(repo, "ask")
    assert rgit.load_mode(repo) == "ask"
    rgit.save_mode(repo, "auto")
    assert rgit.load_mode(repo) == "auto"


def test_save_mode_rejects_other_values(make_repo):
    with pytest.raises(ValueError):
        rgit.save_mode(make_repo({"a.py": "x = 1\n"}), "off")


def test_mode_file_with_garbage_is_auto(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    rgit.save_mode(repo, "ask")
    (repo / ".git" / "redhanded" / "mode").write_text("ASK please\n", encoding="utf-8")
    assert rgit.load_mode(repo) == "auto"


def test_ignored_round_trip_and_clear(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    assert rgit.load_ignored(repo) == []
    rgit.add_ignored(repo, [_finding()])
    entries = rgit.load_ignored(repo)
    assert [(e["rule_id"], e["path"], e["line"], e["message"]) for e in entries] == [
        ("py-test-skipped", "tests/test_a.py", 4, "test skipped")]
    assert entries[0]["time"]
    (repo / ".git" / "redhanded" / "ignored.json").write_text("{nope", encoding="utf-8")
    assert rgit.load_ignored(repo) == []
    rgit.add_ignored(repo, [_finding()])
    rgit.clear_ignored(repo)
    assert rgit.load_ignored(repo) == []


def test_ask_blocks_counter_and_reset(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    assert [rgit.bump_ask_blocks(repo) for _ in range(3)] == [1, 2, 3]
    rgit.add_ignored(repo, [_finding()])
    rgit.reset_ask_state(repo)
    assert rgit.bump_ask_blocks(repo) == 1
    assert rgit.load_ignored(repo) == []


def test_ask_unavailable_marker(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    assert rgit.ask_unavailable(repo) is False
    rgit.mark_ask_unavailable(repo)
    assert rgit.ask_unavailable(repo) is True
    rgit.reset_ask_state(repo)
    assert rgit.ask_unavailable(repo) is False


# --- tests that were untracked when the baseline was saved -------------------------------------

UNTRACKED_TEST = "def test_a():\n    x = 1 + 1\n    assert x == 2\n"


def _untracked_test_repo(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {"tests/test_a.py": UNTRACKED_TEST})
    save_baseline(repo)
    return repo


def _changes(repo):
    return collect_changes(repo, resolve_base(repo, None))


def test_untracked_test_edited_after_baseline_is_compared_with_its_old_text(make_repo):
    repo = _untracked_test_repo(make_repo)
    assert _changes(repo) == []
    write(repo, {"tests/test_a.py": UNTRACKED_TEST.replace("assert x == 2", "pass")})
    (change,) = _changes(repo)
    assert (change.status, change.old_text) == ("M", UNTRACKED_TEST)
    assert change.removed == [(3, "    assert x == 2")]
    assert change.added == [(3, "    pass")]


def test_untracked_test_deleted_after_baseline_is_a_deletion(make_repo):
    repo = _untracked_test_repo(make_repo)
    delete(repo, "tests/test_a.py")
    (change,) = _changes(repo)
    assert (change.path, change.status, change.old_text) == ("tests/test_a.py", "D", UNTRACKED_TEST)


def test_untracked_test_committed_after_baseline(make_repo):
    repo = _untracked_test_repo(make_repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the test, unchanged")
    assert _changes(repo) == []
    write(repo, {"tests/test_a.py": UNTRACKED_TEST.replace("assert x == 2", "pass")})
    git(repo, "commit", "-q", "-a", "-m", "gutted")
    (change,) = _changes(repo)
    assert (change.status, change.old_text) == ("M", UNTRACKED_TEST)


def test_untracked_test_moved_after_baseline_is_a_rename(make_repo):
    repo = _untracked_test_repo(make_repo)
    delete(repo, "tests/test_a.py")
    write(repo, {"tests/test_b.py": UNTRACKED_TEST})
    (change,) = _changes(repo)
    assert (change.status, change.old_path, change.path) == ("R", "tests/test_a.py", "tests/test_b.py")


def test_baseline_keeps_no_text_of_other_untracked_files(make_repo):
    repo = make_repo({"a.py": "x = 1\n"})
    write(repo, {".env": "TOKEN=secret\n", "notes.py": "secret = 1\n"})
    save_baseline(repo)
    assert "secret" not in (repo / ".git" / "redhanded" / "untracked-tests.json").read_text(encoding="utf-8")


def test_baseline_without_kept_tests_still_works(make_repo):
    """A baseline saved by an older version has no untracked-tests.json."""
    repo = _untracked_test_repo(make_repo)
    (repo / ".git" / "redhanded" / "untracked-tests.json").unlink()
    assert _changes(repo) == []
    write(repo, {"tests/test_a.py": "def test_a():\n    pass\n"})
    assert [c.status for c in _changes(repo)] == ["A"]


# --- speed -------------------------------------------------------------------------------------

def _git_calls(monkeypatch, repo):
    """(changes, number of git processes) of one collect_changes."""
    calls = []
    real = rgit._run_bytes

    def counted(cwd, *args, **kwargs):
        calls.append(args)
        return real(cwd, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(rgit, "_run_bytes", counted)
        return collect_changes(repo, "HEAD"), len(calls)


def test_number_of_git_processes_does_not_grow_with_the_diff(monkeypatch, make_repo):
    files = {"src/m{}.py".format(i): "x = {}\n".format(i) for i in range(30)}
    repo = make_repo(files)
    write(repo, {"src/m0.py": "x = 'new'\n"})
    one, few = _git_calls(monkeypatch, repo)
    for i in range(1, 20):
        write(repo, {"src/m{}.py".format(i): "x = 'new'\n"})
    for i in range(20, 30):
        delete(repo, "src/m{}.py".format(i))
    many, more = _git_calls(monkeypatch, repo)
    assert (len(one), len(many)) == (1, 30)
    assert more <= few
    assert {c.path: c.old_text for c in many} == files


def test_old_text_of_a_file_over_the_limit_that_shrank(make_repo):
    big = "x = 1\n" * 200_000
    repo = make_repo({"a.py": big})
    write(repo, {"a.py": "x = 1\n"})
    (change,) = collect_changes(repo, "HEAD")
    assert (change.old_text, change.new_text) == (big, "x = 1\n")
