"""Optional `redhanded.config.json` in the repo root.

    {"rules": {"py-hardcoded-return": "off", "py-test-skipped": "warn"},
     "allow": [{"rule": "test-file-deleted", "path": "tests/test_old.py", "reason": "replaced"}]}
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from .rules import ALL_RULES

CONFIG_NAME = "redhanded.config.json"
SEVERITIES = ("block", "warn", "off")


class ConfigError(Exception):
    pass


def _fail(message: str) -> ConfigError:
    return ConfigError("{}: {}".format(CONFIG_NAME, message))


def _normalize(path: str) -> str:
    path = path.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def load_config(root: Path) -> Dict[str, Any]:
    """Return {"rules": {rule_id: severity}, "allow": [{rule, path, reason}]}."""
    config_path = Path(root) / CONFIG_NAME
    if not config_path.is_file():
        return {"rules": {}, "allow": []}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _fail("cannot read config: {}".format(exc))
    if not isinstance(data, dict):
        raise _fail("top level must be a JSON object")

    rules = data.get("rules", {})
    if not isinstance(rules, dict):
        raise _fail('"rules" must be an object of rule id -> "block", "warn" or "off"')
    for rule_id, severity in rules.items():
        if rule_id not in ALL_RULES:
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
        values["path"] = _normalize(values["path"])
        entries.append(values)
    return {"rules": dict(rules), "allow": entries}
