import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from amagi_pkgcheck.checks import check_many, check_package
from amagi_pkgcheck.config import Config
from amagi_pkgcheck.models import Req
from amagi_pkgcheck.registry import Cache, NetworkError

P = "https://pypi.org/pypi"
N = "https://registry.npmjs.org"
D = "https://api.npmjs.org"


def iso(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def pypi_doc(days=400, repo="https://github.com/a/b", releases=3):
    return {"info": {"version": "1.0", "project_urls": {"Source": repo} if repo else None},
            "releases": {f"1.{i}": [{"upload_time_iso_8601": iso(days)}] for i in range(releases)}}


def npm_doc(days=400, repo="https://github.com/a/b"):
    d = {"dist-tags": {"latest": "1.0.0"}, "versions": {"1.0.0": {}}, "time": {"created": iso(days)}}
    if repo:
        d["repository"] = {"url": repo}
    return d


def codes(res):
    return sorted(f.code for f in res.findings)


def pypi(name):
    return Req("pypi", name)


def npm(name):
    return Req("npm", name)


def test_clean_package_has_no_findings(cfg, stub):
    s = stub({f"{P}/solid-lib/json": pypi_doc()})
    r = check_package(pypi("solid-lib"), cfg, s)
    assert r.findings == [] and r.worst() == "ok"


def test_nonexistent_blocks(cfg, stub):
    r = check_package(pypi("flask-turbo-helper"), cfg, stub())
    assert codes(r) == ["not-found"] and r.worst() == "block"
    r = check_package(npm("left-padder-pro"), cfg, stub())
    assert codes(r) == ["not-found"]


def test_new_package_warns_with_configurable_threshold(cfg, stub):
    s = stub({f"{P}/fresh-lib/json": pypi_doc(days=5)})
    r = check_package(pypi("fresh-lib"), cfg, s)
    assert codes(r) == ["new-package"] and r.worst() == "warn"
    cfg.new_days = 3
    assert check_package(pypi("fresh-lib"), cfg, s).findings == []
    cfg.new_days = 30
    assert codes(check_package(pypi("fresh-lib"), cfg, s)) == ["new-package"]


def test_pypi_has_no_download_check(cfg, stub):
    s = stub({f"{P}/solid-lib/json": pypi_doc()})
    r = check_package(pypi("solid-lib"), cfg, s)
    assert "low-downloads" not in codes(r) and s.calls == [f"{P}/solid-lib/json"]


def test_npm_low_downloads_threshold(cfg, stub):
    routes = {f"{N}/tiny-lib": npm_doc(), f"{D}/downloads/point/last-week/tiny-lib": {"downloads": 40}}
    assert codes(check_package(npm("tiny-lib"), cfg, stub(routes))) == ["low-downloads"]
    cfg.min_downloads = 40
    assert check_package(npm("tiny-lib"), cfg, stub(routes)).findings == []


def test_npm_unknown_downloads_do_not_warn(cfg, stub):
    routes = {f"{N}/tiny-lib": npm_doc(), f"{D}/downloads/point/last-week/tiny-lib": NetworkError("down")}
    assert check_package(npm("tiny-lib"), cfg, stub(routes)).findings == []


def test_missing_repo_warns(cfg, stub):
    s = stub({f"{P}/bare-lib/json": pypi_doc(repo=None)})
    r = check_package(pypi("bare-lib"), cfg, s)
    assert codes(r) == ["no-repo"] and r.worst() == "warn"


def test_typosquat_of_popular_blocks_even_if_registered(cfg, stub):
    s = stub({f"{P}/requets/json": pypi_doc(days=2)})
    r = check_package(pypi("requets"), cfg, s)
    assert "typosquat" in codes(r) and r.worst() == "block"
    assert "'requests'" in next(f.message for f in r.findings if f.code == "typosquat")


def test_typosquat_blocks_without_the_network(cfg, stub):
    s = stub({f"{P}/requets/json": NetworkError("down")})
    r = check_package(pypi("requets"), cfg, s)
    assert "typosquat" in codes(r) and "unverified" in codes(r) and r.worst() == "block"


def test_typo_check_can_be_turned_off(cfg, stub):
    cfg.typo_check = False
    s = stub({f"{P}/requets/json": pypi_doc()})
    assert check_package(pypi("requets"), cfg, s).findings == []


def test_popular_package_never_touches_the_registry(cfg):
    def boom(url, timeout):
        raise AssertionError("registry queried")
    r = check_package(pypi("requests"), cfg, boom)
    assert r.findings == [] and r.popular_rank is not None and "not queried" in r.note
    assert check_package(npm("lodash"), cfg, boom).popular_rank is not None


def test_npm_security_holding_package_blocks(cfg, stub):
    doc = {"dist-tags": {"latest": "0.0.1-security"}, "versions": {"0.0.1-security": {}}, "time": {"created": iso(9)}}
    r = check_package(npm("bad-pkg"), cfg, stub({f"{N}/bad-pkg": doc}))
    assert codes(r) == ["security-hold"] and r.worst() == "block"


def test_network_error_is_unverified_and_never_blocks(cfg, stub):
    s = stub({f"{P}/solid-lib/json": NetworkError("timed out")})
    r = check_package(pypi("solid-lib"), cfg, s)
    assert codes(r) == ["unverified"]
    assert r.worst() == "info" and r.worst(strict=True) == "info"


def test_strict_promotes_warnings_but_not_unverified(cfg, stub):
    s = stub({f"{P}/fresh-lib/json": pypi_doc(days=1)})
    r = check_package(pypi("fresh-lib"), cfg, s)
    assert r.worst() == "warn" and r.worst(strict=True) == "block"


@pytest.mark.parametrize("allow,eco,name,allowed", [
    (["requets"], "pypi", "requets", True),
    (["Requets"], "pypi", "requets", True),
    (["pypi:requets"], "pypi", "requets", True),
    (["npm:requets"], "pypi", "requets", False),
    (["my_private.lib"], "pypi", "My-Private-Lib", True),
    (["@mycorp/*"], "npm", "@mycorp/anything", True),
    (["@mycorp/*"], "npm", "@other/anything", False),
    (["internal-*"], "pypi", "internal-tools", True),
    ([], "pypi", "requets", False),
])
def test_allowlist(allow, eco, name, allowed):
    assert Config(allow=allow).is_allowed(eco, name) is allowed


def test_allowlisted_package_skips_everything(cfg, stub):
    cfg.allow = ["requets"]
    s = stub()
    r = check_package(pypi("requets"), cfg, s)
    assert r.findings == [] and r.allowed and s.calls == []


def test_cache_prevents_second_fetch(cfg, stub, tmp_path):
    s = stub({f"{P}/solid-lib/json": pypi_doc()})
    cache = Cache(tmp_path / "c", ttl_hours=1)
    check_package(pypi("solid-lib"), cfg, s, cache)
    check_package(pypi("solid-lib"), cfg, s, cache)
    assert len(s.calls) == 1


def test_incomplete_npm_facts_are_not_cached(cfg, stub, tmp_path):
    routes = {f"{N}/tiny-lib": npm_doc(), f"{D}/downloads/point/last-week/tiny-lib": NetworkError("down")}
    s = stub(routes)
    cache = Cache(tmp_path / "c", ttl_hours=1)
    check_package(npm("tiny-lib"), cfg, s, cache)
    check_package(npm("tiny-lib"), cfg, s, cache)
    assert len(s.calls) == 4


def test_check_many_keeps_input_order(cfg, stub):
    s = stub({f"{P}/aaa-lib/json": pypi_doc(), f"{P}/bbb-lib/json": pypi_doc(days=1)})
    out = check_many([pypi("bbb-lib"), pypi("aaa-lib"), pypi("ccc-lib")], cfg, s)
    assert [r.req.name for r in out] == ["bbb-lib", "aaa-lib", "ccc-lib"]
    assert [r.worst() for r in out] == ["warn", "ok", "block"]


def test_check_many_gives_up_after_the_budget_and_fails_open(cfg):
    gate = threading.Event()

    def slow(url, timeout):
        gate.wait(5)
        raise NetworkError("late")

    t0 = time.time()
    out = check_many([pypi("slow-one"), pypi("slow-two")], cfg, slow, budget=0.3)
    gate.set()
    assert time.time() - t0 < 3
    assert [r.worst() for r in out] == ["info", "info"] and "budget" in out[0].findings[0].message
