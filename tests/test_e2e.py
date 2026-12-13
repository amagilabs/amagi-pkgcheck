"""End to end: the real CLI in a subprocess against the local fake registry. No live network."""
import json
import shutil
import subprocess

import pytest

from conftest import EXAMPLES, hook_event


def test_check_reports_each_kind_of_finding(run_cli, registry):
    r = run_cli(["check", "acme-parser-demo", "fresh-widget-demo", "mystery-pkg-demo", "requets", "nope-nope-xyz"],
                env=registry.env())
    assert r.returncode == 1
    out = r.stdout
    assert "acme-parser-demo" in out and "BLOCK" in out and "WARN" in out
    assert "new-package" in out and "no-repo" in out and "typosquat" in out and "not-found" in out


def test_check_json_is_machine_readable(run_cli, registry):
    r = run_cli(["check", "fresh-widget-demo", "acme-parser-demo", "--json"], env=registry.env())
    data = json.loads(r.stdout)
    assert r.returncode == 0
    rows = data["results"]
    by = {x["package"]: x for x in rows}
    assert by["acme-parser-demo"]["findings"] == []
    assert [f["code"] for f in by["fresh-widget-demo"]["findings"]] == ["new-package"]


def test_npm_low_downloads_and_scoped(run_cli, registry):
    r = run_cli(["check", "-e", "npm", "tiny-npm-demo", "@acme/widgets-demo", "left-padder-demo"], env=registry.env())
    assert "low-downloads" in r.stdout and r.returncode == 0
    assert any("/downloads/point/last-week/tiny-npm-demo" in p for p in registry.requests)
    assert any("%2F" in p or "@acme/widgets-demo" in p for p in registry.requests)


def test_npm_security_hold_blocks(run_cli, registry):
    r = run_cli(["check", "-e", "npm", "held-by-npm-demo"], env=registry.env())
    assert r.returncode == 1 and "security-hold" in r.stdout


def test_strict_turns_warnings_into_failure(run_cli, registry):
    assert run_cli(["check", "fresh-widget-demo"], env=registry.env()).returncode == 0
    assert run_cli(["check", "fresh-widget-demo", "--strict"], env=registry.env()).returncode == 1


def test_server_error_is_unverified_not_blocking(run_cli, registry):
    r = run_cli(["check", "-e", "npm", "flaky-demo"], env=registry.env())
    assert r.returncode == 0 and ("unverified" in r.stdout.lower() or "??" in r.stdout)


def test_scan_requirements_and_package_json(run_cli, registry):
    r = run_cli(["scan", str(EXAMPLES / "requirements.txt")], env=registry.env())
    assert r.returncode == 1
    for word in ("requets", "flask-turbo-helper", "fresh-widget-demo", "mystery-pkg-demo"):
        assert word in r.stdout
    r = run_cli(["scan", str(EXAMPLES / "package.json")], env=registry.env())
    assert r.returncode == 1 and "lodahs" in r.stdout


def test_scan_missing_file_is_a_usage_error(run_cli):
    r = run_cli(["scan", "nope.txt"])
    assert r.returncode == 2 and r.stderr


@pytest.mark.parametrize("name,code", [("hook_pip_invented.json", 2), ("hook_npm_new.json", 0), ("hook_clean.json", 0)])
def test_shipped_hook_payloads(run_cli, registry, name, code):
    r = run_cli(["hook"], stdin=(EXAMPLES / name).read_text(), env=registry.env())
    assert r.returncode == code, r.stderr


def test_allow_via_env_and_config_file(run_cli, registry, tmp_path):
    stdin = hook_event("pip install flask-turbo-helper")
    env = registry.env()
    assert run_cli(["hook"], stdin=stdin, env=env).returncode == 2
    assert run_cli(["hook"], stdin=stdin, env={**env, "AMAGI_PKGCHECK_ALLOW": "flask-turbo-helper"}).returncode == 0
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".amagi-pkgcheck.toml").write_text('allow = ["flask-turbo-helper"]\n')
    assert run_cli(["hook"], stdin=hook_event("pip install flask-turbo-helper", cwd=proj), env=env).returncode == 0
    assert run_cli(["hook", "--allow", "flask-turbo-helper"], stdin=stdin, env=env).returncode == 0


def test_cache_avoids_second_request_and_no_cache_bypasses(run_cli, registry):
    env = registry.env()
    run_cli(["check", "acme-parser-demo"], env=env)
    n = len(registry.requests)
    assert n >= 1
    run_cli(["check", "acme-parser-demo"], env=env)
    assert len(registry.requests) == n
    run_cli(["check", "acme-parser-demo", "--no-cache"], env=env)
    assert len(registry.requests) == n + 1


def test_popular_packages_never_reach_the_server(run_cli, registry):
    r = run_cli(["check", "requests", "numpy"], env=registry.env())
    assert r.returncode == 0 and registry.requests == []
    r = run_cli(["check", "-e", "npm", "lodash"], env=registry.env())
    assert r.returncode == 0 and registry.requests == []


def test_version_and_help(run_cli):
    from amagi_pkgcheck import __version__
    r = run_cli(["--version"])
    assert r.returncode == 0 and __version__ in (r.stdout + r.stderr)
    r = run_cli(["--help"])
    assert r.returncode == 0 and "install-hook" in r.stdout


def test_install_hook_stdout_is_the_shipped_snippet(run_cli):
    r = run_cli(["install-hook"])
    assert json.loads(r.stdout) == json.loads((EXAMPLES / "settings.snippet.json").read_text())


def test_install_hook_write_into_tmp_settings(run_cli, tmp_path):
    target = tmp_path / "s.json"
    r = run_cli(["install-hook", "--write", "--settings", str(target)])
    assert r.returncode == 0 and "PreToolUse" in target.read_text()
    assert not (tmp_path / "claude-home").exists()


def test_fake_registry_demo_script_runs_offline():
    r = subprocess.run(["python", str(EXAMPLES / "fake_registry.py"), "--help"], capture_output=True, text=True)
    assert r.returncode == 0


def test_console_script_if_installed(tmp_path):
    exe = shutil.which("amagi-pkgcheck")
    if not exe:
        pytest.skip("console script not on PATH in this environment")
    r = subprocess.run([exe, "--version"], capture_output=True, text=True)
    assert r.returncode == 0
