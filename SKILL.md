---
name: amagi-pkgcheck
description: The amagi-pkgcheck CLI checks pip, uv, npm, pnpm and yarn installs before they run, and scans requirements.txt, pyproject.toml and package.json. It looks each package up on PyPI or npm and flags names that do not exist (slopsquatting, an AI inventing a package name), names one typo away from a popular package, packages first published in the last 14 days, npm packages with almost no downloads, and packages with no source repository link. As a Claude Code PreToolUse hook it blocks an install of a nonexistent or typosquatted package before it runs. Use when the user asks whether a package is real or safe to install, wants to vet AI-suggested dependencies, or wants installs checked automatically.
---

# amagi-pkgcheck

## When to use

- You are about to run `pip install`, `npm install`, `uv add` and so on for a package you
  have not used before, or one a model suggested. Check the name first.
- The user wants every install checked automatically (install the hook).
- The user wants a requirements.txt, pyproject.toml or package.json checked.

It is not a vulnerability or malware scanner. It does not read package contents.

## How to invoke

```
amagi-pkgcheck check PKG [PKG ...] [--ecosystem pypi|npm] [--json] [--strict]
amagi-pkgcheck scan FILE [--type requirements|pyproject|package-json] [--json]
amagi-pkgcheck install-hook [--write] [--settings PATH] [--strict]
amagi-pkgcheck --version
```

Common flags: `--allow NAME`, `--new-days N`, `--min-downloads N`, `--timeout S`, `--no-cache`,
`--config FILE`. For `check`, a bare name is PyPI unless `-e npm` is given. `check --command
"pip install x y"` checks the packages in a command line.

## What to read afterward

- Each package prints one tag: `BLOCK` (does not exist, typosquat of a popular package, or npm
  security hold), `WARN` (new, low downloads, no repo; also blocks with `--strict`), `ok`, or
  `??` (could not reach the registry; never blocks).
- Exit codes: 0 nothing blocking, 1 blocking findings, 2 usage error.
- If a package is blocked as `not-found`, do not retry the same name. Find the real package, or
  ask the user. If the user says a flagged package is real, allow it with
  `AMAGI_PKGCHECK_ALLOW=name` or `allow = ["name"]` in `.amagi-pkgcheck.toml`.

## Notes

- Zero dependencies, no telemetry. It talks only to the registries (PyPI JSON API, npm registry
  and npm downloads API). Results are cached on disk for 6 hours.
- PyPI publishes no download counts, so the low-downloads check applies to npm only.
- `install-hook` prints the settings snippet and writes nothing. `--write` merges it into
  `~/.claude/settings.json` (or `--settings PATH`), backing the old file up first.
  Never run `--write` on the user's real settings without being asked.
- Hook mode fails open: if the registry cannot be reached, the install is allowed with a warning.
