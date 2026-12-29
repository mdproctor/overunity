from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional


@dataclass
class CheckContext:
    before_yml: Optional[Dict[str, Any]]
    after_yml: Dict[str, Any]
    pipeline: Optional[Dict[str, Any]]
    timing: List[Dict[str, Any]]
    repo: Optional[str]


@dataclass
class CheckResult:
    name: str
    status: str  # "ok" | "warn" | "error"
    summary: str
    detail: Optional[str] = field(default=None)
    impact: Optional[str] = field(default=None)
