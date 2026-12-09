import json

import pytest

from redhanded.allow import apply_allows
from redhanded.config import ConfigError, load_config
from redhanded.model import FileChange, Finding


def change(path, added, status="M"):
    return FileChange(path, None, status, added, [], None, None, None)


def finding(path="tests/test_a.py", line=10, rule="py-test-skipped", severity="block"):
    return Finding(rule, severity, path, line, "message")


# --- allow comments ----------------------------------------------------------------------------


def test_allow_comment_on_the_line_above():
    f = finding(line=10)
    out = apply_allows([f], [change("tests/test_a.py", [(9, "# redhanded: allow flaky on CI, tracked in #12")])])
    assert out[0].allowed is True
    assert out[0].allow_reason == "flaky on CI, tracked in #12"


def test_allow_comment_two_lines_above_and_on_the_same_line():
    far = apply_allows([finding(line=10)], [change("tests/test_a.py", [(8, "# redhanded: allow why")])])
    same = apply_allows([finding(line=10)], [change("tests/test_a.py", [(10, "x = 1  # redhanded: allow why")])])
    assert far[0].allowed and same[0].allowed


def test_allow_comment_three_lines_above_does_not_count():
    out = apply_allows([finding(line=10)], [change("tests/test_a.py", [(7, "# redhanded: allow why")])])
    assert out[0].allowed is False


def test_allow_comment_below_the_finding_does_not_count():
    out = apply_allows([finding(line=10)], [change("tests/test_a.py", [(11, "# redhanded: allow why")])])
    assert out[0].allowed is False


def test_allow_comment_in_another_file_does_not_count():
    out = apply_allows([finding(line=10)], [change("tests/test_b.py", [(9, "# redhanded: allow why")])])
    assert out[0].allowed is False


@pytest.mark.parametrize("text", [
    "# redhanded: allow",
    "# redhanded: allow   ",
    "// redhanded: allow */",
    "<!-- redhanded: allow -->",
    "# redhanded:allowed because",
])
def test_allow_without_reason_is_ignored(text):
    out = apply_allows([finding(line=10)], [change("tests/test_a.py", [(9, text)])])
    assert out[0].allowed is False


@pytest.mark.parametrize("text,reason", [
    ("// redhanded: allow slow on CI", "slow on CI"),
    ("-- redhanded:allow  needs a database", "needs a database"),
    ("/* redhanded: allow legacy */", "legacy"),
    ("<!-- redhanded: allow legacy -->", "legacy"),
])
def test_allow_comment_prefixes(text, reason):
    out = apply_allows([finding(line=10)], [change("tests/test_a.py", [(9, text)])])
    assert out[0].allow_reason == reason


def test_line_less_finding_is_allowed_by_a_comment_anywhere_in_the_file():
    f = finding(rule="py-test-deleted", line=None)
    out = apply_allows([f], [change("tests/test_a.py", [(40, "# redhanded: allow obsolete feature")])])
    assert out[0].allowed and out[0].allow_reason == "obsolete feature"


def test_pre_existing_comment_is_not_an_added_line():
    # nothing in `added` -> an old comment cannot allow anything
    out = apply_allows([finding(line=10)], [change("tests/test_a.py", [])])
    assert out[0].allowed is False


def test_apply_allows_keeps_order_and_unmatched_findings():
    a, b = finding(line=10), finding(path="tests/test_b.py", line=3)
    out = apply_allows([a, b], [change("tests/test_a.py", [(10, "# redhanded: allow why")])])
    assert [f.path for f in out] == ["tests/test_a.py", "tests/test_b.py"]
    assert [f.allowed for f in out] == [True, False]


# --- config allows -----------------------------------------------------------------------------


def test_config_allow_for_deleted_file():
    f = finding(path="tests/test_legacy.py", line=None, rule="test-file-deleted")
    entries = [{"rule": "test-file-deleted", "path": "tests/test_legacy.py", "reason": "replaced by tests/test_new.py"}]
    out = apply_allows([f], [change("tests/test_legacy.py", [], status="D")], entries)
    assert out[0].allowed and out[0].allow_reason == "replaced by tests/test_new.py"


def test_config_allow_needs_matching_rule_and_path():
    entries = [{"rule": "test-file-deleted", "path": "tests/test_legacy.py", "reason": "gone"}]
    other_rule = finding(path="tests/test_legacy.py", line=None, rule="py-test-deleted")
    other_path = finding(path="tests/test_other.py", line=None, rule="test-file-deleted")
    out = apply_allows([other_rule, other_path], [], entries)
    assert [f.allowed for f in out] == [False, False]


def test_config_allow_applies_to_findings_with_a_line_too():
    entries = [{"rule": "py-test-skipped", "path": "tests/test_a.py", "reason": "tracked"}]
    assert apply_allows([finding(line=10)], [], entries)[0].allowed


# --- load_config -------------------------------------------------------------------------------


def write_config(tmp_path, data):
    text = data if isinstance(data, str) else json.dumps(data)
    (tmp_path / "redhanded.config.json").write_text(text, encoding="utf-8")


def test_missing_config_gives_defaults(tmp_path):
    assert load_config(tmp_path) == {"rules": {}, "allow": []}


def test_config_is_loaded(tmp_path):
    write_config(tmp_path, {
        "rules": {"py-hardcoded-return": "off", "py-test-skipped": "warn"},
        "allow": [{"rule": "test-file-deleted", "path": "tests/x.py", "reason": "moved"}],
    })
    cfg = load_config(tmp_path)
    assert cfg["rules"] == {"py-hardcoded-return": "off", "py-test-skipped": "warn"}
    assert cfg["allow"][0]["reason"] == "moved"


def test_config_sections_are_optional(tmp_path):
    write_config(tmp_path, {})
    assert load_config(tmp_path) == {"rules": {}, "allow": []}


@pytest.mark.parametrize("data", [
    "{not json",
    "[]",
    {"rules": []},
    {"rules": {"py-test-skipped": "maybe"}},
    {"rules": {"no-such-rule": "warn"}},
    {"allow": {}},
    {"allow": ["tests/x.py"]},
    {"allow": [{"rule": "test-file-deleted", "path": "tests/x.py"}]},
    {"allow": [{"rule": "test-file-deleted", "path": "tests/x.py", "reason": "  "}]},
    {"allow": [{"rule": "test-file-deleted", "reason": "moved"}]},
    {"allow": [{"path": "tests/x.py", "reason": "moved"}]},
])
def test_invalid_config_raises(tmp_path, data):
    write_config(tmp_path, data)
    with pytest.raises(ConfigError, match="redhanded.config.json"):
        load_config(tmp_path)


def test_unknown_rule_is_named_in_the_error(tmp_path):
    write_config(tmp_path, {"rules": {"no-such-rule": "warn"}})
    with pytest.raises(ConfigError, match="no-such-rule"):
        load_config(tmp_path)
