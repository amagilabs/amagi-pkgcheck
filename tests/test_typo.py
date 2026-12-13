import socket

import pytest

from amagi_pkgcheck import typo


@pytest.mark.parametrize("a,b,expected", [
    ("requests", "requests", True),
    ("requests", "requets", True),     # deletion
    ("requests", "requestss", True),   # insertion
    ("requests", "reqeusts", True),    # transposition
    ("requests", "rexuests", True),    # substitution
    ("requests", "requeests", True),
    ("requests", "reqests", True),
    ("requests", "reqests2", False),   # two edits
    ("requests", "reqeuets", False),   # transposition + deletion
    ("ab", "ba", True),
    ("abc", "bca", False),
    ("flask", "flasks", True),
    ("flask", "flas", True),
    ("flask", "fla", False),
    ("a", "b", True),
    ("", "a", True),
    ("", "ab", False),
])
def test_within_one(a, b, expected):
    assert typo.within_one(a, b) is expected
    assert typo.within_one(b, a) is expected


def test_bundled_lists_are_real_and_sized():
    py, py_ranks = typo.load_top("pypi")
    npm, npm_ranks = typo.load_top("npm")
    assert len(py) >= 10000 and len(npm) >= 10000
    assert py_ranks["requests"] < 50 and npm_ranks["lodash"] < 500
    assert any(n.startswith("@types/") for n in npm)


@pytest.mark.parametrize("name,target", [
    ("requets", "requests"),
    ("reqeusts", "requests"),
    ("requestss", "requests"),
    ("numpyy", "numpy"),
    ("djanggo", "django"),
    ("pandsa", "pandas"),
    ("rnatplotlib", "matplotlib"),   # rn looks like m
    ("Req-uests", "requests"),       # separators are ignored by the skeleton
])
def test_pypi_lookalikes(name, target):
    got = typo.find_lookalikes("pypi", name)
    assert got and got[0].target == target


@pytest.mark.parametrize("name,target", [
    ("lodahs", "lodash"),
    ("expres", "express"),
    ("crossenv", "cross-env"),
    ("reacts", "react"),
])
def test_npm_lookalikes(name, target):
    assert target in [m.target for m in typo.find_lookalikes("npm", name)]


def test_popular_names_are_never_flagged():
    for n in ("requests", "numpy", "Pillow", "python-dateutil", "python_dateutil", "PyYAML"):
        assert typo.find_lookalikes("pypi", n) == [], n
    for n in ("lodash", "react", "cross-env", "@types/node", "JSONStream"):
        assert typo.find_lookalikes("npm", n) == [], n


def test_pep503_only_on_pypi():
    assert typo.popular_rank("pypi", "Python_DateUtil") == typo.popular_rank("pypi", "python-dateutil")
    assert typo.popular_rank("pypi", "python-dateutil") is not None


def test_unrelated_and_short_names_are_not_flagged():
    assert typo.find_lookalikes("pypi", "flask-turbo-helper") == []
    assert typo.find_lookalikes("pypi", "acme-parser-demo") == []
    assert typo.find_lookalikes("pypi", "ab") == []
    assert typo.find_lookalikes("npm", "zzz") == []


def test_lookalike_reports_rank_and_kind():
    m = typo.find_lookalikes("pypi", "requets")[0]
    assert (m.kind, m.rank) == ("edit", typo.popular_rank("pypi", "requests"))
    assert typo.find_lookalikes("pypi", "rnatplotlib")[0].kind == "confusable"


def test_skeleton():
    assert typo.skeleton("py-yaml") == typo.skeleton("pyyaml")
    assert typo.skeleton("g00gle") == typo.skeleton("google")
    assert typo.skeleton("vvhat") == typo.skeleton("what")


def test_typosquat_check_needs_no_network(monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    assert typo.find_lookalikes("pypi", "requets")
