from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass
class FileChange:
    path: str
    old_path: Optional[str]
    status: str  # "A", "M", "D", "R"
    added: List[Tuple[int, str]]
    removed: List[Tuple[int, str]]
    old_text: Optional[str]
    new_text: Optional[str]
    skipped_reason: Optional[str]


@dataclass
class Finding:
    rule_id: str
    severity: str  # "block" or "warn"
    path: str
    line: Optional[int]
    message: str
    allowed: bool = False
    allow_reason: Optional[str] = None
    ignored: bool = False  # the user chose "ignore" in the ask-mode dialog
