"""Settings: defaults < project file < environment < command-line flags.

Project file: `.amagi-pkgcheck.toml` or `.amagi-pkgcheck.json`, found by walking up from the
working directory. `AMAGI_PKGCHECK_CONFIG` points at one file explicitly.
"""

from __future__ import annotations

import fnmatch
import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .models import normalize_name

CONFIG_NAMES = (".amagi-pkgcheck.toml", ".amagi-pkgcheck.json")

DEFAULT_PYPI_URL = "https://pypi.org/pypi"
DEFAULT_NPM_URL = "https://registry.npmjs.org"
DEFAULT_NPM_DOWNLOADS_URL = "https://api.npmjs.org"

_KNOWN = {"allow", "new_days", "min_downloads", "strict", "timeout", "cache_ttl_hours", "cache", "typo_check"}


@dataclass
class Config:
    allow: list = field(default_factory=list)
    new_days: int = 14
    min_downloads: int = 100  # npm downloads in the last week
    strict: bool = False
    timeout: float = 5.0
    cache: bool = True
    cache_ttl_hours: float = 6.0
    typo_check: bool = True
    hook_budget: float = 15.0  # seconds before remaining lookups are given up as "unverified"
    pypi_url: str = DEFAULT_PYPI_URL
    npm_url: str = DEFAULT_NPM_URL
    npm_downloads_url: str = DEFAULT_NPM_DOWNLOADS_URL
    warnings: list = field(default_factory=list)
    source: Optional[str] = None

    def is_allowed(self, ecosystem: str, name: str) -> bool:
        key = normalize_name(ecosystem, name)
        for entry in self.allow:
            e = str(entry).strip().lower()
            if not e:
                continue
            if ":" in e and e.split(":", 1)[0] in ("pypi", "npm"):
                eco, e = e.split(":", 1)
                if eco != ecosystem:
                    continue
            if ecosystem == "pypi":
                e = normalize_name("pypi", e) if not any(c in e for c in "*?[") else e
            if fnmatch.fnmatchcase(key, e):
                return True
        return False


def find_project_file(start: Path) -> Optional[Path]:
    start = start.resolve()
    for d in (start, *start.parents):
        for name in CONFIG_NAMES:
            p = d / name
            if p.is_file():
                return p
    return None


def _read_file(path: Path) -> dict:
    raw = path.read_bytes()
    if path.suffix == ".json":
        data = json.loads(raw.decode("utf-8-sig"))
    else:
        data = tomllib.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("top level must be a table/object")
    return data


def _apply(cfg: Config, data: dict, where: str) -> None:
    for k, v in data.items():
        if k not in _KNOWN:
            cfg.warnings.append(f"{where}: unknown key {k!r} ignored")
            continue
        try:
            if k == "allow":
                if isinstance(v, str):
                    v = [v]
                if not isinstance(v, list):
                    raise TypeError("must be a list of names")
                cfg.allow = [str(x) for x in v]
            elif k in ("new_days", "min_downloads"):
                setattr(cfg, k, int(v))
            elif k in ("timeout", "cache_ttl_hours"):
                setattr(cfg, k, float(v))
            else:
                if not isinstance(v, bool):
                    raise TypeError("must be true or false")
                setattr(cfg, k, v)
        except (TypeError, ValueError) as e:
            cfg.warnings.append(f"{where}: bad value for {k}: {e}")


def _truthy(v: Optional[str]) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


def load_config(cwd: Optional[Path] = None, env: Optional[dict] = None, config_path: Optional[str] = None) -> Config:
    """Build a Config. Never raises: a bad file becomes a warning and is skipped."""
    env = os.environ if env is None else env
    cfg = Config()
    cwd = Path(cwd) if cwd else Path.cwd()

    explicit = config_path or env.get("AMAGI_PKGCHECK_CONFIG")
    try:
        path = Path(explicit) if explicit else find_project_file(cwd)
    except OSError:
        path = None
    if path is not None:
        try:
            _apply(cfg, _read_file(path), str(path))
            cfg.source = str(path)
        except (OSError, ValueError) as e:  # includes JSON and TOML decode errors
            cfg.warnings.append(f"{path}: could not read config ({e}); using defaults")

    allow_env = env.get("AMAGI_PKGCHECK_ALLOW", "")
    if allow_env.strip():
        cfg.allow = cfg.allow + [x for x in allow_env.replace(",", " ").split() if x]
    if _truthy(env.get("AMAGI_PKGCHECK_STRICT")):
        cfg.strict = True
    if _truthy(env.get("AMAGI_PKGCHECK_NO_CACHE")):
        cfg.cache = False
    for var, attr, conv in (
        ("AMAGI_PKGCHECK_NEW_DAYS", "new_days", int),
        ("AMAGI_PKGCHECK_MIN_DOWNLOADS", "min_downloads", int),
        ("AMAGI_PKGCHECK_TIMEOUT", "timeout", float),
    ):
        if env.get(var):
            try:
                setattr(cfg, attr, conv(env[var]))
            except ValueError:
                cfg.warnings.append(f"{var}={env[var]!r} is not a number; ignored")
    cfg.pypi_url = (env.get("AMAGI_PKGCHECK_PYPI_URL") or DEFAULT_PYPI_URL).rstrip("/")
    cfg.npm_url = (env.get("AMAGI_PKGCHECK_NPM_URL") or DEFAULT_NPM_URL).rstrip("/")
    cfg.npm_downloads_url = (env.get("AMAGI_PKGCHECK_NPM_DOWNLOADS_URL") or DEFAULT_NPM_DOWNLOADS_URL).rstrip("/")
    return cfg


def hook_disabled(env: Optional[dict] = None) -> bool:
    env = os.environ if env is None else env
    return _truthy(env.get("AMAGI_PKGCHECK_DISABLE"))
