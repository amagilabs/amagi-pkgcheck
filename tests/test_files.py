import json

import pytest

from amagi_pkgcheck.parsers import (detect_file_kind, parse_package_json, parse_pyproject,
                                    parse_requirements_file, scan_file)


def pairs(res):
    return [(r.ecosystem, r.name) for r in res.reqs]


def test_requirements_basics(tmp_path):
    f = tmp_path / "requirements.txt"
    f.write_text(
        "# comment\n"
        "requests[security]>=2.0  # trailing comment\n"
        "Flask_Cors==4.0 ; python_version >= '3.9'\n"
        "numpy==1.26 \\\n    --hash=sha256:abc123 \\\n    --hash=sha256:def456\n"
        "pytest>=7,<9\n"
        "\n"
        "-c constraints.txt\n"
        "--pre\n"
        "-e .\n"
        "-e git+https://example.invalid/x.git#egg=x\n"
        "git+https://example.invalid/y.git#egg=y\n"
        "https://example.invalid/z-1.0.tar.gz\n"
        "./local/pkg\n"
        "foo @ https://example.invalid/foo.zip\n"
        "wheel-1.0-py3-none-any.whl\n"
    )
    res = parse_requirements_file(f)
    assert pairs(res) == [("pypi", "requests"), ("pypi", "Flask_Cors"), ("pypi", "numpy"), ("pypi", "pytest")]
    assert res.reqs[0].spec == ">=2.0" and res.reqs[0].source == "requirements.txt"
    assert len(res.notes) == 5  # git+, url, path, direct ref, wheel; -e lines are silent options


def test_requirements_include_and_cycle(tmp_path):
    (tmp_path / "base.txt").write_text("alpha\n-r more.txt\n")
    (tmp_path / "more.txt").write_text("beta\n-r base.txt\n")  # cycle
    (tmp_path / "requirements.txt").write_text("-r base.txt\ngamma\nalpha\n")
    res = parse_requirements_file(tmp_path / "requirements.txt")
    assert sorted(n for _, n in pairs(res)) == ["alpha", "beta", "gamma"]


def test_requirements_custom_index_skips_file(tmp_path):
    f = tmp_path / "requirements.txt"
    f.write_text("--index-url https://private.example/simple\nsecret-lib\n")
    res = parse_requirements_file(f)
    assert res.reqs == [] and "custom index" in res.notes[0]
    f.write_text("--extra-index-url https://private.example/simple\nsecret-lib\n")
    assert pairs(parse_requirements_file(f)) == [("pypi", "secret-lib")]
    f.write_text("--index-url https://pypi.org/simple\nplain\n")
    assert pairs(parse_requirements_file(f)) == [("pypi", "plain")]


def test_requirements_missing_file_is_note(tmp_path):
    res = parse_requirements_file(tmp_path / "nope.txt")
    assert res.reqs == [] and "could not read" in res.notes[0]


PYPROJECT = """
[build-system]
requires = ["setuptools>=68", "wheel"]

[project]
name = "demo"
dependencies = ["requests>=2", "Rich", "internal-lib @ git+https://example.invalid/x.git", "vendored"]

[project.optional-dependencies]
dev = ["pytest>=7"]
docs = ["mkdocs"]

[dependency-groups]
lint = ["ruff", {include-group = "dev"}]

[tool.uv]
dev-dependencies = ["mypy"]

[tool.uv.sources]
vendored = { path = "../vendored" }
"""


def test_pyproject_pep621_groups_and_uv_sources(tmp_path):
    f = tmp_path / "pyproject.toml"
    f.write_text(PYPROJECT)
    res = parse_pyproject(f)
    got = [n for _, n in pairs(res)]
    assert got == ["requests", "Rich", "pytest", "mkdocs", "ruff", "setuptools", "wheel", "mypy"]
    assert any("vendored" in n and "non-PyPI" in n for n in res.notes)
    assert any("internal-lib" in n for n in res.notes)


def test_pyproject_poetry(tmp_path):
    f = tmp_path / "pyproject.toml"
    f.write_text(
        "[tool.poetry.dependencies]\npython = '^3.11'\nrequests = '^2'\nlocal = { path = '../x' }\n"
        "gitdep = { git = 'https://example.invalid/g.git' }\nextra = { version = '1', optional = true }\n"
        "[tool.poetry.group.dev.dependencies]\npytest = '*'\n"
    )
    res = parse_pyproject(f)
    assert [n for _, n in pairs(res)] == ["requests", "extra", "pytest"]
    assert len(res.notes) == 2


def test_pyproject_bad_toml_is_note(tmp_path):
    f = tmp_path / "pyproject.toml"
    f.write_text("[project\nname=")
    res = parse_pyproject(f)
    assert res.reqs == [] and "could not read" in res.notes[0]


def test_package_json(tmp_path):
    f = tmp_path / "package.json"
    f.write_text(json.dumps({
        "dependencies": {
            "express": "^4.19", "@scope/pkg": "1.0.0", "alias-name": "npm:real-name@^2",
            "local": "file:../local", "linked": "link:../x", "ws-dep": "workspace:*", "gh": "github:user/repo",
            "gh2": "user/repo", "tarball": "https://example.invalid/x.tgz", "gitdep": "git+https://example.invalid/x.git",
        },
        "devDependencies": {"vitest": "^1", "tag": "latest"},
        "optionalDependencies": {"fsevents": "*"},
        "peerDependencies": {"react": ">=17 || ^18"},
        "overrides": {"ignored-here": "1"},
    }))
    res = parse_package_json(f)
    assert [n for _, n in pairs(res)] == ["express", "@scope/pkg", "real-name", "vitest", "tag", "fsevents", "react"]
    assert len(res.notes) == 7


def test_package_json_invalid(tmp_path):
    f = tmp_path / "package.json"
    f.write_text("{nope")
    assert "could not read" in parse_package_json(f).notes[0]
    f.write_text("[]")
    assert "not an object" in parse_package_json(f).notes[0]


@pytest.mark.parametrize("name,kind", [
    ("package.json", "package-json"), ("pyproject.toml", "pyproject"), ("requirements.txt", "requirements"),
    ("requirements-dev.txt", "requirements"), ("deps.in", "requirements"), ("Cargo.toml", None), ("go.mod", None),
])
def test_detect_file_kind(name, kind, tmp_path):
    assert detect_file_kind(tmp_path / name) == kind


def test_scan_file_unknown_type_raises(tmp_path):
    f = tmp_path / "Cargo.toml"
    f.write_text("")
    with pytest.raises(ValueError):
        scan_file(f)
    (tmp_path / "x.dat").write_text("flask\n")
    assert pairs(scan_file(tmp_path / "x.dat", "requirements")) == [("pypi", "flask")]
