from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Tuple

from ..model import FileChange, Finding

# A rule sees every change (needed for move detection) and the repo root.
Rule = Callable[[List[FileChange], Path], List[Finding]]

# rule_id -> (default severity, rule function). Rule modules register themselves below.
ALL_RULES: Dict[str, Tuple[str, Rule]] = {}


def run_rules(changes: List[FileChange], severities: Dict[str, str], root: Path) -> List[Finding]:
    """Run every registered rule that is not switched off.

    `severities` maps rule ids to "block", "warn" or "off" and overrides the default. Without an
    entry for the rule, a finding keeps the severity its rule gave it (a rule may report some
    cases as "warn" although its default is "block"); a finding without one gets the default.
    Changes with a `skipped_reason` (binary, too large) are not shown to the rules.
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
                                "Rule {} could not read this change (code nested too deeply). Review the "
                                "diff by hand.".format(rule_id))]
        for finding in produced:
            if rule_id in severities:
                finding.severity = severity
            elif not finding.severity:
                finding.severity = default
            findings.append(finding)
    return findings


from . import common  # noqa: E402  (registers the common rules)

ALL_RULES.update(common.RULES)

from . import python  # noqa: E402  (registers the Python rules)

ALL_RULES.update(python.RULES)

from . import javascript  # noqa: E402  (registers the JavaScript rules)

ALL_RULES.update(javascript.RULES)

from . import dbt  # noqa: E402  (registers the dbt rules)

ALL_RULES.update(dbt.RULES)

from . import values  # noqa: E402  (registers the tolerance and expected-value rules)

ALL_RULES.update(values.RULES)
