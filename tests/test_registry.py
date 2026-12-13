import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from amagi_pkgcheck.models import Facts
from amagi_pkgcheck.registry import (Cache, FetchResult, NetworkError, fetch_npm, fetch_pypi, parse_time,
                                     urllib_fetch)

PYPI = "https://pypi.example/pypi"
NPM = "https://npm.example"
DL = "https://dl.example"


def iso(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def test_pypi_earliest_upload_across_releases_and_files(stub):
    doc = {"info": {"version": "3.0", "project_urls": {"Source": "https://github.com/a/b"}},
           "releases": {"1.0": [{"upload_time_iso_8601": iso(100)}, {"upload_time_iso_8601": iso(120)}],
                        "2.0": [{"upload_time_iso_8601": iso(10)}], "2.1": [], "3.0": [{"upload_time": "2020-01-01T00:00:00"}]}}
    f = fetch_pypi("pkg", PYPI, stub({f"{PYPI}/pkg/json": doc}), 5)
    assert f.exists and f.release_count == 3 and f.latest_version == "3.0"
    assert f.first_published.startswith("2020-01-01")  # the oldest of all files
    assert f.repo_url == "https://github.com/a/b" and f.weekly_downloads is None


def test_pypi_404_means_not_found(stub):
    assert fetch_pypi("ghost", PYPI, stub(), 5).exists is False


def test_pypi_repo_detection(stub):
    def facts(info):
        return fetch_pypi("p", PYPI, stub({f"{PYPI}/p/json": {"info": info, "releases": {"1": [{"upload_time_iso_8601": iso(1)}]}}}), 5)

    assert facts({"home_page": "https://github.com/x/y"}).repo_url == "https://github.com/x/y"
    assert facts({"project_urls": {"Homepage": "https://gitlab.com/x/y"}}).repo_url
    assert facts({"project_urls": {"Source": "git+https://codeberg.org/x/y.git"}}).repo_url
    docs_only = facts({"project_urls": {"Documentation": "https://x.readthedocs.io"}, "home_page": "https://example.org"})
    assert docs_only.repo_url is None and docs_only.link_count == 2
    none = facts({"project_urls": None, "home_page": ""})
    assert none.repo_url is None and none.link_count == 0
    assert facts({"project_urls": {"Source": "https://github.com.evil.example/x"}}).repo_url is None


def test_pypi_garbage_is_network_error_not_nonexistence(stub):
    with pytest.raises(NetworkError):
        fetch_pypi("p", PYPI, stub({f"{PYPI}/p/json": FetchResult(200, b"<html>captive portal</html>")}), 5)
    with pytest.raises(NetworkError):
        fetch_pypi("p", PYPI, stub({f"{PYPI}/p/json": FetchResult(200, b"[1,2]")}), 5)
    with pytest.raises(NetworkError):
        fetch_pypi("p", PYPI, stub({f"{PYPI}/p/json": NetworkError("HTTP 503")}), 5)


def test_npm_facts(stub):
    doc = {"name": "pkg", "dist-tags": {"latest": "1.2.0"}, "versions": {"1.0.0": {}, "1.2.0": {}},
           "time": {"created": iso(30), "modified": iso(1)}, "repository": "github:user/pkg"}
    f = fetch_npm("pkg", NPM, DL, stub({f"{NPM}/pkg": doc, f"{DL}/downloads/point/last-week/pkg": {"downloads": 77}}), 5)
    assert f.exists and f.release_count == 2 and f.latest_version == "1.2.0"
    assert f.weekly_downloads == 77 and f.repo_url == "https://github.com/user/pkg"
    assert 29 < (datetime.now(timezone.utc) - parse_time(f.first_published)).days + 1 <= 31


def test_npm_scoped_names_are_encoded_for_the_registry_and_raw_for_downloads(stub):
    s = stub({f"{NPM}/@scope%2Fname": {"versions": {"1.0.0": {}}, "time": {"created": iso(5)}}})
    f = fetch_npm("@scope/name", NPM, DL, s, 5)
    assert f.exists
    assert s.calls == [f"{NPM}/@scope%2Fname", f"{DL}/downloads/point/last-week/@scope/name"]
    assert f.weekly_downloads == 0  # downloads API 404 for an unknown package is zero


def test_npm_unpublished_or_empty_is_nonexistent(stub):
    f = fetch_npm("p", NPM, DL, stub({f"{NPM}/p": {"versions": {"1.0.0": {}}, "time": {"unpublished": {"time": iso(1)}}}}), 5)
    assert f.exists is False
    f = fetch_npm("p", NPM, DL, stub({f"{NPM}/p": {"versions": {}, "time": {}}}), 5)
    assert f.exists is False


def test_npm_security_holding_package(stub):
    by_version = {"dist-tags": {"latest": "0.0.1-security"}, "versions": {"0.0.1-security": {}}, "time": {"created": iso(9)}}
    assert fetch_npm("p", NPM, DL, stub({f"{NPM}/p": by_version}), 5).security_hold
    by_desc = {"description": "Security holding package", "dist-tags": {"latest": "0.0.1"}, "versions": {"0.0.1": {}},
               "time": {"created": iso(9)}}
    assert fetch_npm("p", NPM, DL, stub({f"{NPM}/p": by_desc}), 5).security_hold


def test_npm_downloads_api_down_is_unknown_not_zero(stub):
    doc = {"versions": {"1.0.0": {}}, "time": {"created": iso(9)}}
    s = stub({f"{NPM}/p": doc, f"{DL}/downloads/point/last-week/p": NetworkError("timed out")})
    assert fetch_npm("p", NPM, DL, s, 5).weekly_downloads is None


def test_npm_created_falls_back_to_oldest_version_time(stub):
    doc = {"versions": {"1.0.0": {}}, "time": {"modified": iso(1), "1.0.0": iso(40), "1.1.0": iso(5)}}
    f = fetch_npm("p", NPM, DL, stub({f"{NPM}/p": doc}), 5)
    assert 39 < (datetime.now(timezone.utc) - parse_time(f.first_published)).days + 1 <= 41


@pytest.mark.parametrize("value", ["2024-05-01T12:00:00.123456Z", "2024-05-01T12:00:00.123456789Z",
                                   "2024-05-01T12:00:00", "2024-05-01T12:00:00+00:00"])
def test_parse_time_variants(value):
    assert parse_time(value).year == 2024


@pytest.mark.parametrize("value", [None, "", "yesterday", 5])
def test_parse_time_rejects_junk(value):
    assert parse_time(value) is None


def test_urllib_fetch_unreachable_raises_network_error():
    with pytest.raises(NetworkError):
        urllib_fetch("http://127.0.0.1:1/x", 2)


# ---- cache


def facts(name="p", exists=True, fetched=None):
    return Facts("pypi", name, exists=exists, first_published="2024-01-01T00:00:00Z",
                 fetched_at=time.time() if fetched is None else fetched)


def test_cache_roundtrip_and_key_separation(tmp_path):
    c = Cache(tmp_path / "c", ttl_hours=1)
    c.put(facts(), "https://a")
    assert c.get("pypi", "p", "https://a").first_published == "2024-01-01T00:00:00Z"
    assert c.get("pypi", "p", "https://b") is None  # a fake registry never answers for the real one
    assert c.get("npm", "p", "https://a") is None


def test_cache_ttl(tmp_path):
    c = Cache(tmp_path, ttl_hours=1)
    now = time.time()
    c.put(facts(fetched=now - 3000), "u")
    assert c.get("pypi", "p", "u", now=now) is not None
    c.put(facts(fetched=now - 3700), "u")
    assert c.get("pypi", "p", "u", now=now) is None


def test_cache_negative_answers_expire_sooner(tmp_path):
    c = Cache(tmp_path, ttl_hours=6)
    now = time.time()
    c.put(facts(exists=False, fetched=now - 1000), "u")
    assert c.get("pypi", "p", "u", now=now) is None
    c.put(facts(exists=False, fetched=now - 100), "u")
    assert c.get("pypi", "p", "u", now=now) is not None


def test_cache_disabled_and_zero_ttl(tmp_path):
    for c in (Cache(tmp_path / "x", enabled=False), Cache(tmp_path / "y", ttl_hours=0), Cache(None)):
        c.put(facts(), "u")
        assert c.get("pypi", "p", "u") is None
    assert not (tmp_path / "x").exists() and not (tmp_path / "y").exists()


def test_cache_survives_corrupt_and_unwritable(tmp_path):
    c = Cache(tmp_path, ttl_hours=1)
    c.put(facts(), "u")
    for p in tmp_path.glob("*.json"):
        p.write_text("{not json")
    assert c.get("pypi", "p", "u") is None
    blocker = tmp_path / "afile"
    blocker.write_text("x")
    Cache(blocker / "sub", ttl_hours=1).put(facts(), "u")  # parent is a file: must not raise


def test_cache_file_is_plain_json(tmp_path):
    c = Cache(tmp_path, ttl_hours=1)
    c.put(facts(), "u")
    (p,) = tmp_path.glob("*.json")
    assert json.loads(p.read_text())["name"] == "p"
