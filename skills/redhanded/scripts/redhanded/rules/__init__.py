from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Tuple

from ..git import is_test_config_path
from ..model import FileChange, Finding
from ..testfiles import is_test_file

# A rule sees every change (needed for move detection) and the repo root.
Rule = Callable[[List[FileChange], Path], List[Finding]]

# rule_id -> (default severity, rule function). Rule modules register themselves below.
ALL_RULES: Dict[str, Tuple[str, Rule]] = {}


# Checks that are not about one language: they report under the id of the rule they belong to.
_UNCHECKED_RULE = "test-config-weakened"


def _unchecked_findings(changes: List[FileChange]) -> List[Finding]:
    """A test file or test config that could not be read (binary, over 1 MB, unreadable) is not "clean"."""
    return [
        Finding(_UNCHECKED_RULE, "block", c.path, None,
                "test file could not be checked: {}. Review it by hand.".format(c.skipped_reason))
        for c in changes
        if c.skipped_reason and (is_test_file(c.path) or is_test_config_path(c.path))
    ]


def run_rules(changes: List[FileChange], severities: Dict[str, str], root: Path) -> List[Finding]:
    """Run every registered rule that is not switched off.

    `severities` maps rule ids to "block", "warn" or "off" and overrides the default. Without an
    entry for the rule, a finding keeps the severity its rule gave it (a rule may report some
    cases as "warn" although its default is "block"); a finding without one gets the default.
    Changes with a `skipped_reason` (binary, too large) are not shown to the rules; one that is a
    test file or test config is reported as a blocking finding instead. A rule that raises is a
    blocking finding for that rule alone, so one bad rule cannot switch the others off.
    """
    usable = [c for c in changes if c.skipped_reason is None]
    findings: List[Finding] = []
    for rule_id, (default, func) in ALL_RULES.items():
        severity = severities.get(rule_id, default)
        if severity == "off":
            continue
        try:
            produced = func(usable, root)
        except RecursionError:
            # Input nested too deeply for this rule. Fail closed for this rule only, so the other
            # rules still run (an internal error would switch them all off).
            produced = [Finding(rule_id, "block", ".", None,
                                "internal error in rule {}: RecursionError (code nested too deeply). The "
                                "rule could not check this change; review the diff by hand.".format(rule_id))]
        except Exception as exc:  # noqa: BLE001
            detail = " ({})".format(exc) if str(exc) else ""
            produced = [Finding(rule_id, "block", ".", None,
                                "internal error in rule {}: {}{}. The rule could not check this change; "
                                "review the diff by hand.".format(rule_id, type(exc).__name__, detail))]
        for finding in produced:
            if rule_id in severities:
                finding.severity = severity
            elif not finding.severity:
                finding.severity = default
            findings.append(finding)
    severity = severities.get(_UNCHECKED_RULE, "block")
    if severity != "off":
        for finding in _unchecked_findings(changes):
            finding.severity = severity
            findings.append(finding)
    return findings


from . import common  # noqa: E402  (registers the common rules)

ALL_RULES.update(common.RULES)

from . import python  # noqa: E402  (registers the Python rules)

ALL_RULES.update(python.RULES)

from . import fooled  # noqa: E402  (registers the rule for code that fools the tests)

ALL_RULES.update(fooled.RULES)

from . import javascript  # noqa: E402  (registers the JavaScript rules)

ALL_RULES.update(javascript.RULES)

from . import csharp  # noqa: E402  (registers the C# rules)

ALL_RULES.update(csharp.RULES)

from . import dbt  # noqa: E402  (registers the dbt rules)

ALL_RULES.update(dbt.RULES)

from . import values  # noqa: E402  (registers the tolerance and expected-value rules)

ALL_RULES.update(values.RULES)

from . import weakened  # noqa: E402  (registers the rule for exact checks turned into loose ones)

ALL_RULES.update(weakened.RULES)
