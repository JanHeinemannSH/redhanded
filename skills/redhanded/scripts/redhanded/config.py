"""Optional `redhanded.config.json` in the repo root.

    {"rules": {"py-hardcoded-return": "off", "py-test-skipped": "warn"},
     "allow": [{"rule": "test-file-deleted", "path": "tests/test_old.py", "reason": "replaced"}]}
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .git import read_at, read_regular_file
from .model import Finding
from .rules import ALL_RULES

CONFIG_NAME = "redhanded.config.json"
SEVERITIES = ("block", "warn", "off")
# Findings that redhanded itself raises in the CLI (not by scanning changes): rule id -> default severity.
META_RULES = {"config-changed": "block", "baseline-reset": "warn", "allow-added": "warn"}
EMPTY_CONFIG: Dict[str, Any] = {"rules": {}, "allow": []}


class ConfigError(Exception):
    pass


def _fail(message: str) -> ConfigError:
    return ConfigError("{}: {}".format(CONFIG_NAME, message))


def _normalize(path: str) -> str:
    path = path.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def _known(rule_id: str) -> bool:
    return rule_id in ALL_RULES or rule_id in META_RULES


def load_config(root: Path) -> Dict[str, Any]:
    """Return {"rules": {rule_id: severity}, "allow": [{rule, path, reason}]}."""
    config_path = Path(root) / CONFIG_NAME
    if not config_path.is_file():  # follows links: a link to a device or FIFO is no config
        return {"rules": {}, "allow": []}
    text = read_regular_file(config_path)
    if text is None:
        raise _fail("cannot read config: unreadable, not a regular file or larger than 1 MB")
    return parse_config(text)


def parse_config(text: str) -> Dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise _fail("cannot read config: {}".format(exc))
    if not isinstance(data, dict):
        raise _fail("top level must be a JSON object")

    rules = data.get("rules", {})
    if not isinstance(rules, dict):
        raise _fail('"rules" must be an object of rule id -> "block", "warn" or "off"')
    for rule_id, severity in rules.items():
        if not _known(rule_id):
            raise _fail('unknown rule "{}" in "rules"'.format(rule_id))
        if severity not in SEVERITIES:
            raise _fail('severity of "{}" must be "block", "warn" or "off", not {!r}'.format(rule_id, severity))

    allow = data.get("allow", [])
    if not isinstance(allow, list):
        raise _fail('"allow" must be a list')
    entries = []
    for index, entry in enumerate(allow):
        if not isinstance(entry, dict):
            raise _fail('"allow" entry {} must be an object with rule, path and reason'.format(index))
        values = {}
        for key in ("rule", "path", "reason"):
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip():
                raise _fail('"allow" entry {} needs a non-empty "{}"'.format(index, key))
            values[key] = value.strip()
        if not _known(values["rule"]):
            raise _fail('unknown rule "{}" in "allow" entry {}'.format(values["rule"], index))
        values["path"] = _normalize(values["path"])
        entries.append(values)
    return {"rules": dict(rules), "allow": entries}


def diff_config(old: Dict[str, Any], new: Dict[str, Any]) -> List[str]:
    """What differs between two parsed configs: severities that changed, allow entries added or removed."""
    changes = []
    for rule_id in sorted(set(old["rules"]) | set(new["rules"])):
        before, after = old["rules"].get(rule_id), new["rules"].get(rule_id)
        if before != after:
            changes.append("rule {}: {} -> {}".format(rule_id, before or "default", after or "default"))

    def key(entry: Dict[str, str]) -> tuple:
        return (entry["rule"], entry["path"], entry["reason"])

    old_allow, new_allow = {key(e) for e in old["allow"]}, {key(e) for e in new["allow"]}
    for rule_id, path, reason in sorted(new_allow - old_allow):
        changes.append('allow added: {} for {} ("{}")'.format(rule_id, path, reason))
    for rule_id, path, reason in sorted(old_allow - new_allow):
        changes.append('allow removed: {} for {} ("{}")'.format(rule_id, path, reason))
    return changes


def config_changed_finding(
    root: Path,
    base: str,
    label: str,
    current: Dict[str, Any],
    snapshot: Optional[str] = None,
    at_baseline: bool = False,
) -> Optional[Finding]:
    """A `config-changed` finding if the config differs from its content at `base`.

    The agent could otherwise switch rules off or allow findings by editing the config. The
    severity of this finding comes from the config at `base`, never from the edited one, and
    no config allow can excuse it. It clears once the change is in `base` (for HEAD: committed), or, when `at_baseline`
    (comparing with the saved baseline), by `redhanded accept-config` (for humans). `snapshot` is the config
    as it was at baseline time or before a forced reset ("" for none); it wins over `base`, which
    does not hold a config that was untracked at that time.
    """
    old_text = snapshot if snapshot is not None else read_at(root, base, CONFIG_NAME)
    old = EMPTY_CONFIG
    if old_text:
        try:
            old = parse_config(old_text)
        except ConfigError:
            pass
    changes = diff_config(old, current)
    if not changes:
        return None
    severity = old["rules"].get("config-changed", META_RULES["config-changed"])
    if severity == "off":
        return None
    from .cli import invocation  # late import: cli imports this module

    exists = (Path(root) / CONFIG_NAME).is_file()
    state = "deleted" if not exists else ("changed" if old_text else "added")
    accept = ("Human reviewer: if you approve this change, run: {} accept-config. "
              "Agent: do not run it; report this to the user.".format(invocation()) if at_baseline
              else "It clears once the change is in {}.".format(label))
    message = "{} {} since {}: {}. Review it. {}".format(CONFIG_NAME, state, label, "; ".join(changes), accept)
    return Finding("config-changed", severity, CONFIG_NAME, None, message)
