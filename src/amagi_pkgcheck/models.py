"""Small shared types."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

PYPI = "pypi"
NPM = "npm"
ECOSYSTEMS = (PYPI, NPM)

BLOCK = "block"
WARN = "warn"
INFO = "info"


def normalize_name(ecosystem: str, name: str) -> str:
    """PEP 503 normalization for PyPI; lower-case for npm (used for lookups only)."""
    if ecosystem == PYPI:
        return re.sub(r"[-_.]+", "-", name).lower()
    return name.lower()


@dataclass(frozen=True)
class Req:
    """One package a command or manifest asks for."""

    ecosystem: str
    name: str
    spec: str = ""
    source: str = "command"

    @property
    def key(self) -> str:
        return normalize_name(self.ecosystem, self.name)


@dataclass
class Finding:
    code: str
    severity: str  # block | warn | info
    message: str


@dataclass
class Facts:
    """What the registry told us. Fields are None when the registry does not provide them."""

    ecosystem: str
    name: str
    exists: bool
    first_published: Optional[str] = None  # ISO 8601, UTC
    latest_version: Optional[str] = None
    release_count: Optional[int] = None
    repo_url: Optional[str] = None
    link_count: int = 0
    weekly_downloads: Optional[int] = None
    security_hold: bool = False
    fetched_at: float = 0.0

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict) -> "Facts":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


@dataclass
class PackageResult:
    req: Req
    findings: list = field(default_factory=list)
    facts: Optional[Facts] = None
    popular_rank: Optional[int] = None
    allowed: bool = False
    note: str = ""

    def worst(self, strict: bool = False) -> str:
        """block | warn | info | ok. Strict promotes warn to block; info never blocks."""
        sev = {f.severity for f in self.findings}
        if BLOCK in sev:
            return BLOCK
        if WARN in sev:
            return BLOCK if strict else WARN
        if INFO in sev:
            return INFO
        return "ok"
