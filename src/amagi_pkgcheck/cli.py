"""Command line: check, scan, hook, install-hook."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from . import __version__
from .checks import check_many
from .config import Config, load_config
from .hook import evaluate_command, make_cache, run_hook
from .models import BLOCK, ECOSYSTEMS, NPM, PYPI, Req
from .parsers import ParseResult, parse_npm_spec, parse_pip_spec, scan_file
from .registry import urllib_fetch
from .report import format_text, to_json
from .settings import SettingsError, default_settings_path, snippet, write_settings

#: Swapped out by tests; the one place the network layer is chosen.
FETCHER = urllib_fetch


def _common(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("checks")
    g.add_argument("--strict", action="store_true", help="treat warnings (new, low downloads, no repo) as blocking")
    g.add_argument("--allow", action="append", default=[], metavar="PKG",
                   help="never flag this package (repeatable; supports * wildcards and a pypi:/npm: prefix)")
    g.add_argument("--new-days", type=int, metavar="N", help="warn on packages first published fewer than N days ago (default 14)")
    g.add_argument("--min-downloads", type=int, metavar="N", help="warn on npm packages under N downloads last week (default 100)")
    g.add_argument("--timeout", type=float, metavar="SEC", help="per-request network timeout (default 5)")
    g.add_argument("--no-cache", action="store_true", help="do not read or write the on-disk cache")
    g.add_argument("--config", metavar="FILE", help="settings file (default: .amagi-pkgcheck.toml/.json found upwards from here)")


def _apply(cfg: Config, args) -> Config:
    cfg.allow = list(cfg.allow) + list(args.allow or [])
    if args.strict:
        cfg.strict = True
    if args.new_days is not None:
        cfg.new_days = args.new_days
    if args.min_downloads is not None:
        cfg.min_downloads = args.min_downloads
    if args.timeout is not None:
        cfg.timeout = args.timeout
    if args.no_cache:
        cfg.cache = False
    return cfg


def _config(args) -> Config:
    cfg = _apply(load_config(config_path=getattr(args, "config", None)), args)
    for w in cfg.warnings:
        print(f"amagi-pkgcheck: warning: {w}", file=sys.stderr)
    return cfg


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="amagi-pkgcheck",
        description="Check packages against PyPI and npm before they are installed: invented names, "
                    "typosquats of popular packages, brand-new packages, barely downloaded packages, no source repo.",
    )
    ap.add_argument("--version", action="version", version=f"amagi-pkgcheck {__version__}")
    sub = ap.add_subparsers(dest="cmd", metavar="{check,scan,hook,install-hook}")

    c = sub.add_parser("check", help="check package names, or the installs in a shell command")
    c.add_argument("packages", nargs="*", help="names, optionally with a version (requests>=2, lodash@4) or an npm:/pypi: prefix")
    c.add_argument("--ecosystem", "-e", choices=ECOSYSTEMS, help="registry for bare names (default pypi; @scope/name is npm)")
    c.add_argument("--command", metavar="CMD", help="dry-run what the hook would check in this shell command")
    c.add_argument("--json", action="store_true", help="machine-readable output")
    c.add_argument("--brief", action="store_true", help="hide the per-package registry facts")
    _common(c)

    s = sub.add_parser("scan", help="check every dependency in requirements.txt, pyproject.toml or package.json")
    s.add_argument("files", nargs="+")
    s.add_argument("--type", choices=("requirements", "pyproject", "package-json"), help="override file type detection")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.add_argument("-v", "--verbose", action="store_true", help="show the per-package registry facts")
    _common(s)

    h = sub.add_parser("hook", help="Claude Code PreToolUse hook: reads the event JSON on stdin, exits 2 to block")
    _common(h)

    i = sub.add_parser("install-hook", help="print (or with --write, merge in) the Claude Code settings.json entry")
    i.add_argument("--write", action="store_true", help="merge the entry into a settings file (backs it up first)")
    i.add_argument("--settings", metavar="PATH", help="settings file to write (default ~/.claude/settings.json)")
    i.add_argument("--strict", action="store_true", help="wire `hook --strict`")
    return ap


def _parse_pkg_args(args) -> ParseResult:
    res = ParseResult()
    for raw in args.packages:
        eco = args.ecosystem
        text = raw
        for e in ECOSYSTEMS:
            if raw.lower().startswith(e + ":"):
                eco, text = e, raw[len(e) + 1:]
        if eco is None:
            eco = NPM if text.startswith("@") else PYPI
        name, spec, why = (parse_pip_spec(text) if eco == PYPI else parse_npm_spec(text))
        if why:
            res.notes.append(f"skipped {raw!r}: {why}")
        else:
            res.add(Req(eco, name, spec or "", "argument"))
    return res


def _emit(results: list, notes: list, cfg: Config, as_json: bool, verbose: bool) -> int:
    if as_json:
        print(json.dumps(to_json(results, cfg.strict, notes), indent=2))
    else:
        print(format_text(results, cfg.strict, verbose=verbose, notes=notes))
    return 1 if any(r.worst(cfg.strict) == BLOCK for r in results) else 0


def cmd_check(args) -> int:
    cfg = _config(args)
    if not args.packages and not args.command:
        print("amagi-pkgcheck check: give package names or --command", file=sys.stderr)
        return 2
    parsed = _parse_pkg_args(args) if args.packages else ParseResult()
    cache = make_cache(cfg)
    results = check_many(parsed.reqs, cfg, FETCHER, cache)
    notes = list(parsed.notes)
    if args.command:
        more, cnotes = evaluate_command(args.command, cfg, FETCHER, cache, cwd=Path.cwd())
        results += more
        notes += cnotes
    if not results:
        for n in notes:
            print(f"note: {n}", file=sys.stderr)
        print("amagi-pkgcheck: no registry packages found to check", file=sys.stderr)
        return 0 if args.command else 2
    return _emit(results, notes, cfg, args.json, verbose=not args.brief)


def cmd_scan(args) -> int:
    cfg = _config(args)
    parsed = ParseResult()
    for f in args.files:
        p = Path(f)
        if not p.is_file():
            print(f"amagi-pkgcheck scan: {f}: no such file", file=sys.stderr)
            return 2
        try:
            parsed.extend(scan_file(p, args.type))
        except ValueError as e:
            print(f"amagi-pkgcheck scan: {e}", file=sys.stderr)
            return 2
    if not parsed.reqs:
        for n in parsed.notes:
            print(f"note: {n}", file=sys.stderr)
        print("amagi-pkgcheck: no registry dependencies found in the given file(s)", file=sys.stderr)
        return 0
    results = check_many(parsed.reqs, cfg, FETCHER, make_cache(cfg))
    return _emit(results, parsed.notes, cfg, args.json, verbose=args.verbose)


def cmd_hook(args) -> int:
    try:
        text = sys.stdin.read()
        return run_hook(text, fetcher=FETCHER, overrides=lambda cfg: _apply(cfg, args))
    except Exception as e:  # never let our own bug block a tool call
        print(f"amagi-pkgcheck: internal error ({e.__class__.__name__}: {e}); allowing the call", file=sys.stderr)
        return 0


def cmd_install_hook(args) -> int:
    if not args.write:
        print(snippet(args.strict))
        where = args.settings or str(default_settings_path())
        print(
            f"\n# Add this to the settings file Claude Code reads (for you: {where}), merging with any\n"
            f"# existing \"hooks\" block. Or run: amagi-pkgcheck install-hook --write [--settings PATH]\n"
            f"# Nothing was written.",
            file=sys.stderr,
        )
        return 0
    path = Path(args.settings) if args.settings else default_settings_path()
    try:
        print(write_settings(path, args.strict))
    except (SettingsError, OSError) as e:
        print(f"amagi-pkgcheck install-hook: {e}", file=sys.stderr)
        return 1
    return 0


def main(argv: Optional[list] = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.cmd is None:
        ap.print_help()
        return 2
    return {"check": cmd_check, "scan": cmd_scan, "hook": cmd_hook, "install-hook": cmd_install_hook}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
