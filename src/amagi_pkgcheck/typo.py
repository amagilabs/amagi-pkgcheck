"""Offline look-alike check against the bundled lists of popular packages.

The lists are plain text, one name per line, most popular first. No network is used.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from .models import NPM, PYPI, normalize_name

#: How many of the top-ranked names are used as typosquat *targets*. Membership in the
#: full list is what makes a name "itself popular" (and exempt).
TARGET_TOP_N = 5000
#: Names shorter than this are never compared; two-letter names are one edit from half the registry.
MIN_LEN = 4

_FILES = {PYPI: "pypi_top.txt", NPM: "npm_top.txt"}
_CONFUSABLE = str.maketrans({"0": "o", "1": "l", "i": "l"})


@dataclass(frozen=True)
class Lookalike:
    target: str
    rank: int  # 1-based
    kind: str  # "edit" or "confusable"


@lru_cache(maxsize=None)
def load_top(ecosystem: str) -> tuple:
    """Return (names in rank order, {normalized name: rank})."""
    text = resources.files("amagi_pkgcheck").joinpath("data", _FILES[ecosystem]).read_text(encoding="utf-8")
    names = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    ranks: dict = {}
    for i, n in enumerate(names, 1):
        ranks.setdefault(normalize_name(ecosystem, n), i)
    return tuple(names), ranks


def popular_rank(ecosystem: str, name: str):
    """1-based rank in the bundled list, or None."""
    return load_top(ecosystem)[1].get(normalize_name(ecosystem, name))


def within_one(a: str, b: str) -> bool:
    """True if a and b are at most one edit apart: substitution, insertion, deletion or
    swap of two adjacent characters (Damerau-Levenshtein distance <= 1)."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        i = 0
        while a[i] == b[i]:
            i += 1
        if a[i + 1:] == b[i + 1:]:
            return True
        return i + 1 < la and a[i] == b[i + 1] and a[i + 1] == b[i] and a[i + 2:] == b[i + 2:]
    if la > lb:
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def skeleton(name: str) -> str:
    """Collapse separators and look-alike glyphs: 0->o, 1->l, i->l, rn->m, vv->w."""
    s = name.lower()
    for sep in "-_.":
        s = s.replace(sep, "")
    s = s.replace("rn", "m").replace("vv", "w")
    return s.translate(_CONFUSABLE)


@lru_cache(maxsize=None)
def _index(ecosystem: str) -> tuple:
    names, _ = load_top(ecosystem)
    by_len: dict = {}
    by_skel: dict = {}
    for rank, raw in enumerate(names[:TARGET_TOP_N], 1):
        n = normalize_name(ecosystem, raw)
        if len(n) < MIN_LEN:
            continue
        by_len.setdefault(len(n), []).append((n, rank))
        by_skel.setdefault(skeleton(n), (n, rank))
    return by_len, by_skel


def find_lookalikes(ecosystem: str, name: str, limit: int = 3) -> list:
    """Popular packages that `name` could be mistaken for. Empty when `name` is itself popular."""
    n = normalize_name(ecosystem, name)
    if n in load_top(ecosystem)[1] or len(n) < MIN_LEN:
        return []
    by_len, by_skel = _index(ecosystem)
    out = {}
    for length in (len(n) - 1, len(n), len(n) + 1):
        for target, rank in by_len.get(length, ()):
            if within_one(n, target):
                out[target] = Lookalike(target, rank, "edit")
    hit = by_skel.get(skeleton(n))
    if hit and hit[0] != n and hit[0] not in out:
        out[hit[0]] = Lookalike(hit[0], hit[1], "confusable")
    return sorted(out.values(), key=lambda x: x.rank)[:limit]
