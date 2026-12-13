"""Claude Code PreToolUse hook: read the event from stdin, check installs, exit 2 to block."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional, TextIO

from .checks import check_many
from .config import Config, hook_disabled, load_config
from .models import BLOCK, INFO, WARN
from .parsers import extract_installs
from .registry import Cache, Fetcher, default_cache_dir, urllib_fetch

HOOK_TOOLS = {"Bash", "PowerShell"}
MAX_PACKAGES = 100


def make_cache(cfg: Config) -> Cache:
    return Cache(default_cache_dir(), cfg.cache_ttl_hours, enabled=cfg.cache)


def evaluate_command(command: str, cfg: Config, fetcher: Fetcher, cache: Optional[Cache], cwd=None,
                     powershell: bool = False):
    """Return (results, notes) for every package in `command`."""
    parsed = extract_installs(command, cwd=cwd, powershell=powershell)
    reqs = parsed.reqs
    notes = list(parsed.notes)
    if len(reqs) > MAX_PACKAGES:
        notes.append(f"{len(reqs)} packages found; only the first {MAX_PACKAGES} were checked")
        reqs = reqs[:MAX_PACKAGES]
    return check_many(reqs, cfg, fetcher, cache, budget=cfg.hook_budget), notes


def block_message(command: str, blockers: list, warners: list, cfg: Config) -> str:
    cmd = command if len(command) <= 200 else command[:197] + "..."
    out = [f"amagi-pkgcheck: blocked this install ({cmd})"]
    for r in blockers:
        for f in r.findings:
            if f.severity == BLOCK or (cfg.strict and f.severity == WARN):
                out.append(f"  {r.req.name} ({r.req.ecosystem}): {f.code}: {f.message}")
    for r in warners:
        for f in r.findings:
            out.append(f"  {r.req.name} ({r.req.ecosystem}): warning, {f.code}: {f.message}")
    out.append(
        "Check the spelling, or choose a package you have verified. Do not retry the same name. "
        "If the package is real (a private package, say), ask the user to allow it: set "
        "AMAGI_PKGCHECK_ALLOW=<name> or add it to `allow` in .amagi-pkgcheck.toml."
    )
    return "\n".join(out)


def run_hook(stdin_text: str, cfg: Optional[Config] = None, fetcher: Fetcher = urllib_fetch,
             cache: Optional[Cache] = None, err: Optional[TextIO] = None, overrides=None) -> int:
    """Return the exit code: 2 to block, 0 otherwise (including every failure of our own)."""
    err = err or sys.stderr
    try:
        payload = json.loads(stdin_text)
    except ValueError:
        print("amagi-pkgcheck: could not parse the hook input as JSON; allowing the call", file=err)
        return 0
    if not isinstance(payload, dict) or payload.get("tool_name") not in HOOK_TOOLS:
        return 0
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or not command.strip():
        return 0
    if hook_disabled():
        print("amagi-pkgcheck: disabled by AMAGI_PKGCHECK_DISABLE; not checking", file=err)
        return 0
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) and os.path.isdir(payload.get("cwd", "")) else None
    if cfg is None:
        cfg = load_config(Path(cwd) if cwd else None)
        if overrides:
            overrides(cfg)
    for w in cfg.warnings:
        print(f"amagi-pkgcheck: warning: {w}", file=err)
    if cache is None:
        cache = make_cache(cfg)
    results, notes = evaluate_command(command, cfg, fetcher, cache, cwd=cwd,
                                      powershell=payload.get("tool_name") == "PowerShell")
    if not results:
        return 0
    blockers = [r for r in results if r.worst(cfg.strict) == BLOCK]
    warners = [r for r in results if r.worst(cfg.strict) == WARN]
    unverified = [r for r in results if r.worst(cfg.strict) == INFO]
    if blockers:
        print(block_message(command, blockers, warners, cfg), file=err)
        for r in unverified:
            print(f"amagi-pkgcheck: could not verify {r.req.name}: {r.findings[0].message}", file=err)
        return 2
    for r in warners:
        for f in r.findings:
            print(f"amagi-pkgcheck: warning: {r.req.name} ({r.req.ecosystem}) {f.code}: {f.message}", file=err)
    for r in unverified:
        print(f"amagi-pkgcheck: warning: {r.req.name} ({r.req.ecosystem}) unverified: {r.findings[0].message}; "
              f"allowing the install", file=err)
    return 0
