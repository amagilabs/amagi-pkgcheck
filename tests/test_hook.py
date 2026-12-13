import io
import json

from conftest import hook_event
from amagi_pkgcheck.config import Config
from amagi_pkgcheck.hook import run_hook
from amagi_pkgcheck.registry import NetworkError

P = "https://pypi.org/pypi"


def go(text, cfg, fetcher):
    err = io.StringIO()
    rc = run_hook(text, cfg, fetcher, None, err)
    return rc, err.getvalue()


def good_doc():
    return {"info": {"version": "1", "project_urls": {"Source": "https://github.com/a/b"}},
            "releases": {"1": [{"upload_time_iso_8601": "2020-01-01T00:00:00Z"}]}}


def test_invented_package_blocks_with_reason(cfg, stub):
    rc, err = go(hook_event("pip install flask-turbo-helper"), cfg, stub())
    assert rc == 2
    assert "flask-turbo-helper" in err and "slopsquatting" in err and "AMAGI_PKGCHECK_ALLOW" in err


def test_clean_install_passes_silently(cfg, stub):
    rc, err = go(hook_event("pip install solid-lib"), cfg, stub({f"{P}/solid-lib/json": good_doc()}))
    assert rc == 0 and err == ""


def test_non_install_commands_never_hit_the_network(cfg):
    def boom(url, timeout):
        raise AssertionError("network used")
    for c in ("ls -la", "git commit -m 'pip install nothing'", "echo pip install foo", "pip list", "npm test"):
        assert go(hook_event(c), cfg, boom) == (0, "")


def test_other_tools_and_missing_fields_are_ignored(cfg, stub):
    for ev in ({"tool_name": "Read", "tool_input": {"file_path": "x"}},
               {"tool_name": "Bash"}, {"tool_name": "Bash", "tool_input": {"command": ""}},
               {"tool_name": "Bash", "tool_input": "pip install foo"}, [], 5):
        assert go(json.dumps(ev), cfg, stub())[0] == 0


def test_garbage_stdin_fails_open(cfg, stub):
    rc, err = go("not json at all", cfg, stub())
    assert rc == 0 and "allowing the call" in err


def test_network_failure_fails_open_with_warning(cfg, stub):
    rc, err = go(hook_event("pip install solid-lib"), cfg, stub({f"{P}/solid-lib/json": NetworkError("timed out")}))
    assert rc == 0 and "unverified" in err and "allowing" in err


def test_new_package_warns_only_unless_strict(cfg, stub):
    from datetime import datetime, timedelta, timezone
    doc = good_doc()
    doc["releases"]["1"][0]["upload_time_iso_8601"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    s = stub({f"{P}/fresh-lib/json": doc})
    rc, err = go(hook_event("pip install fresh-lib"), cfg, s)
    assert rc == 0 and "warning" in err and "new-package" in err
    cfg.strict = True
    rc, err = go(hook_event("pip install fresh-lib"), cfg, s)
    assert rc == 2 and "new-package" in err


def test_typosquat_blocks_even_when_network_is_down(cfg, stub):
    rc, err = go(hook_event("pip install requets"), cfg, stub({f"{P}/requets/json": NetworkError("down")}))
    assert rc == 2 and "requests" in err


def test_one_bad_package_blocks_the_whole_command(cfg, stub):
    s = stub({f"{P}/solid-lib/json": good_doc()})
    rc, err = go(hook_event("pip install solid-lib invented-thing-xyz"), cfg, s)
    assert rc == 2 and "invented-thing-xyz" in err and "solid-lib (pypi): " not in err


def test_allowlist_unblocks(cfg, stub):
    cfg.allow = ["flask-turbo-helper"]
    assert go(hook_event("pip install flask-turbo-helper"), cfg, stub())[0] == 0


def test_chained_and_wrapped_commands(cfg, stub):
    for c in ("cd x && pip install ghost-pkg-1", "sudo -H pip install ghost-pkg-1",
              "bash -c 'pip install ghost-pkg-1'", "python -m pip install ghost-pkg-1",
              "uv pip install ghost-pkg-1", "uv add ghost-pkg-1"):
        assert go(hook_event(c), cfg, stub())[0] == 2, c
    for c in ("npm i ghost-pkg-1", "pnpm add ghost-pkg-1", "yarn add ghost-pkg-1"):
        assert go(hook_event(c), cfg, stub())[0] == 2, c


def test_powershell_tool(cfg, stub):
    rc, _ = go(hook_event("pip install ghost-pkg-1; Write-Host done", tool="PowerShell"), cfg, stub())
    assert rc == 2


def test_requirements_file_is_read_relative_to_payload_cwd(cfg, stub, tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "reqs.txt").write_text("ghost-from-file\n")
    rc, err = go(hook_event("pip install -r reqs.txt", cwd=proj), cfg, stub())
    assert rc == 2 and "ghost-from-file" in err


def test_disable_env(cfg, stub, monkeypatch):
    monkeypatch.setenv("AMAGI_PKGCHECK_DISABLE", "1")
    rc, err = go(hook_event("pip install ghost-pkg-1"), cfg, stub())
    assert rc == 0 and "disabled" in err


def test_block_message_is_one_actionable_text(cfg, stub):
    _, err = go(hook_event("npm install ghost-npm-pkg"), cfg, stub())
    assert err.startswith("amagi-pkgcheck: blocked this install")
    assert "ghost-npm-pkg (npm): not-found" in err


def test_subprocess_block_exit_code_and_stderr(run_cli, registry):
    r = run_cli(["hook"], stdin=hook_event("pip install flask-turbo-helper"), env=registry.env())
    assert r.returncode == 2 and "flask-turbo-helper" in r.stderr and r.stdout == ""


def test_subprocess_fails_open_when_registry_unreachable(run_cli):
    env = {"AMAGI_PKGCHECK_PYPI_URL": "http://127.0.0.1:1/pypi", "AMAGI_PKGCHECK_TIMEOUT": "1"}
    r = run_cli(["hook"], stdin=hook_event("pip install some-real-looking-pkg"), env=env)
    assert r.returncode == 0 and "unverified" in r.stderr


def test_subprocess_typosquat_blocks_offline(run_cli):
    env = {"AMAGI_PKGCHECK_PYPI_URL": "http://127.0.0.1:1/pypi", "AMAGI_PKGCHECK_TIMEOUT": "1"}
    r = run_cli(["hook"], stdin=hook_event("pip install requets"), env=env)
    assert r.returncode == 2 and "requests" in r.stderr


def test_subprocess_empty_stdin_allows(run_cli):
    assert run_cli(["hook"], stdin="").returncode == 0
