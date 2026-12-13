import json

import pytest

from amagi_pkgcheck.config import find_project_file, hook_disabled, load_config


def test_defaults():
    c = load_config()
    assert (c.new_days, c.min_downloads, c.strict, c.cache, c.timeout) == (14, 100, False, True, 5.0)
    assert c.allow == [] and c.warnings == [] and c.source is None
    assert c.pypi_url == "https://pypi.org/pypi" and c.npm_url == "https://registry.npmjs.org"
    assert c.npm_downloads_url == "https://api.npmjs.org"


def test_toml_file_found_upwards(tmp_path):
    (tmp_path / ".amagi-pkgcheck.toml").write_text('allow = ["a", "b"]\nnew_days = 30\nstrict = true\nmin_downloads = 5\n')
    deep = tmp_path / "x" / "y"
    deep.mkdir(parents=True)
    c = load_config(deep)
    assert c.allow == ["a", "b"] and c.new_days == 30 and c.strict is True and c.min_downloads == 5
    assert c.source.endswith(".amagi-pkgcheck.toml")
    assert find_project_file(deep) == (tmp_path / ".amagi-pkgcheck.toml").resolve()


def test_json_file(tmp_path):
    (tmp_path / ".amagi-pkgcheck.json").write_text(json.dumps({"allow": "solo", "timeout": 2, "cache": False}))
    c = load_config(tmp_path)
    assert c.allow == ["solo"] and c.timeout == 2.0 and c.cache is False


def test_toml_wins_over_json_in_same_folder(tmp_path):
    (tmp_path / ".amagi-pkgcheck.toml").write_text("new_days = 1\n")
    (tmp_path / ".amagi-pkgcheck.json").write_text('{"new_days": 2}')
    assert load_config(tmp_path).new_days == 1


def test_bad_files_degrade_to_warnings(tmp_path):
    f = tmp_path / ".amagi-pkgcheck.toml"
    f.write_text("allow = [")
    c = load_config(tmp_path)
    assert c.new_days == 14 and "could not read config" in c.warnings[0]
    f.write_text('new_days = "soon"\nmystery = 1\nstrict = "yes"\nallow = 5\n')
    c = load_config(tmp_path)
    assert c.new_days == 14 and len(c.warnings) == 4


def test_env_overrides(tmp_path, monkeypatch):
    (tmp_path / ".amagi-pkgcheck.toml").write_text('allow = ["fromfile"]\nnew_days = 30\n')
    monkeypatch.setenv("AMAGI_PKGCHECK_ALLOW", "one, two  three")
    monkeypatch.setenv("AMAGI_PKGCHECK_STRICT", "1")
    monkeypatch.setenv("AMAGI_PKGCHECK_NEW_DAYS", "3")
    monkeypatch.setenv("AMAGI_PKGCHECK_MIN_DOWNLOADS", "x")
    monkeypatch.setenv("AMAGI_PKGCHECK_NO_CACHE", "true")
    monkeypatch.setenv("AMAGI_PKGCHECK_PYPI_URL", "http://127.0.0.1:9/pypi/")
    c = load_config(tmp_path)
    assert c.allow == ["fromfile", "one", "two", "three"]
    assert c.strict and c.new_days == 3 and c.cache is False
    assert c.min_downloads == 100 and "AMAGI_PKGCHECK_MIN_DOWNLOADS" in c.warnings[0]
    assert c.pypi_url == "http://127.0.0.1:9/pypi"


def test_explicit_config_path(tmp_path, monkeypatch):
    f = tmp_path / "elsewhere.toml"
    f.write_text("new_days = 99\n")
    assert load_config(tmp_path / "nowhere", config_path=str(f)).new_days == 99
    monkeypatch.setenv("AMAGI_PKGCHECK_CONFIG", str(f))
    assert load_config(tmp_path).new_days == 99


@pytest.mark.parametrize("value,expected", [("1", True), ("true", True), ("YES", True), ("0", False), ("", False)])
def test_disable_env(value, expected, monkeypatch):
    monkeypatch.setenv("AMAGI_PKGCHECK_DISABLE", value)
    assert hook_disabled() is expected


def test_example_config_loads_without_warnings():
    from conftest import EXAMPLES
    c = load_config(config_path=str(EXAMPLES / "amagi-pkgcheck.example.toml"))
    assert c.warnings == [] and "@mycorp/*" in c.allow
