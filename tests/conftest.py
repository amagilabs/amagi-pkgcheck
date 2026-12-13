import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from amagi_pkgcheck.config import Config
from amagi_pkgcheck.registry import FetchResult

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def _load_fake_module():
    spec = importlib.util.spec_from_file_location("fake_registry", EXAMPLES / "fake_registry.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FAKE = _load_fake_module()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No test reads the real environment, config, cache or ~/.claude."""
    for k in list(os.environ):
        if k.startswith("AMAGI_PKGCHECK_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("AMAGI_PKGCHECK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


@pytest.fixture
def cfg():
    return Config()


class StubFetcher:
    """Injectable network layer: url -> dict (200 JSON), FetchResult, or an exception to raise.
    Unlisted URLs answer 404, like a package that does not exist."""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.calls = []

    def __call__(self, url, timeout):
        self.calls.append(url)
        r = self.routes.get(url)
        if r is None:
            return FetchResult(404)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, FetchResult):
            return r
        return FetchResult(200, json.dumps(r).encode())


@pytest.fixture
def stub():
    return StubFetcher


@pytest.fixture
def fake():
    return FAKE


@pytest.fixture
def registry():
    with FAKE.FakeRegistry() as reg:
        yield reg


@pytest.fixture
def run_cli(tmp_path):
    """Run the real CLI in a subprocess: run_cli(args, stdin=None, env=None, cwd=None)."""

    def _run(args, stdin=None, env=None, cwd=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith("AMAGI_PKGCHECK_")}
        e["AMAGI_PKGCHECK_CACHE_DIR"] = str(tmp_path / "cache")
        e["CLAUDE_CONFIG_DIR"] = str(tmp_path / "claude-home")
        e["NO_PROXY"] = e["no_proxy"] = "127.0.0.1,localhost"
        e["PYTHONIOENCODING"] = "utf-8"
        e.update(env or {})
        return subprocess.run(
            [sys.executable, "-m", "amagi_pkgcheck", *args], input=stdin, capture_output=True, text=True,
            env=e, cwd=str(cwd or tmp_path / "work"), timeout=60,
        )

    return _run


def hook_event(command, tool="Bash", cwd=None):
    ev = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": command}}
    if cwd:
        ev["cwd"] = str(cwd)
    return json.dumps(ev)
