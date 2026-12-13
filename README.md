# amagi-pkgcheck

A Claude Code hook that checks every `pip install`, `npm install` and `uv add` before it runs, and stops the ones that name a package that doesn't exist or is a typo of a popular one. It also checks `requirements.txt`, `pyproject.toml` and `package.json` from the command line.

![demo](assets/demo.gif)

AI coding agents sometimes invent package names, and attackers register the invented names with malware inside (slopsquatting). A model that gets `ERROR: No matching distribution` usually tries another name. A model that finds a freshly registered package installs it. amagi-pkgcheck asks the registry first.

It has no runtime dependencies, sends nothing anywhere except the PyPI and npm registries it checks, and has no telemetry.

## Install

```
pipx install amagi-pkgcheck
```

It isn't on PyPI yet. Until it is, install from a clone:

```
git clone https://github.com/amagilabs/amagi-pkgcheck
cd amagi-pkgcheck
pipx install .
```

Needs Python 3.11+.

## What it checks

| Check | Result | Notes |
|-------|--------|-------|
| The package does not exist on the registry | BLOCK | Only a 404 counts. A timeout or 5xx never does. |
| The name is one edit (or one look-alike character) from a popular package | BLOCK | Offline, from a bundled list. See [Typosquat list](#typosquat-list). |
| npm only: the package was replaced by npm's security placeholder | BLOCK | The original was removed as malicious. |
| First published fewer than 14 days ago (`--new-days`) | WARN | |
| npm only: fewer than 100 downloads last week (`--min-downloads`) | WARN | PyPI publishes no download counts. |
| No source repository or homepage link in the registry metadata | WARN | |

WARN findings print a warning and let the install go ahead. Add `--strict` to make them block too. A registry that can't be reached is reported as `??` and never blocks.

## Usage

### Check names

```
amagi-pkgcheck check flask-turbo-helper requets fresh-widget-demo acme-parser-demo
```

The registry in this README's examples is the local fake one that ships in `examples/` (`python examples/fake_registry.py`), so every name below is made up and you can reproduce the output offline. The "N days ago" figures are computed from today, so yours will differ. `requests` and `lodash` are real.

```
BLOCK  flask-turbo-helper  pypi  not-found: not on PyPI. If an AI suggested it, the name may be invented (slopsquatting)
BLOCK  requets             pypi  typosquat: one edit away from the popular PyPI package 'requests' (rank 7); not on the popular list itself
                                 new-package: first published 1 day ago (2026-12-12); threshold is 14 days
                                 no-repo: no source repository link in the registry metadata
                                 latest 1.0.0, 1 release, first published 2026-12-12, no repo link, downloads: not published by PyPI
WARN   fresh-widget-demo   pypi  new-package: first published 2 days ago (2026-12-11); threshold is 14 days
                                 latest 1.0.0, 1 release, first published 2026-12-11, repo https://github.com/example/fresh-widget-demo, downloads: not published by PyPI
ok     acme-parser-demo    pypi  no findings
                                 latest 1.5.0, 6 releases, first published 2025-10-19, repo https://github.com/example/acme-parser-demo, downloads: not published by PyPI

4 checked: 2 blocked, 1 warned, 1 ok
```

Exit code is 1 when anything blocks, 0 otherwise. For npm, add `-e npm` (or `--ecosystem npm`). Scoped names work.

```
amagi-pkgcheck check -e npm tiny-npm-demo lodahs left-padder-demo
```

```
WARN   tiny-npm-demo     npm   low-downloads: 3 downloads in the last week; threshold is 100
                               latest 1.1.0, 2 releases, first published 2025-11-08, repo git+https://github.com/example/tiny-npm-demo.git, 3 downloads last week
BLOCK  lodahs            npm   typosquat: one edit away from the popular npm package 'lodash' (rank 101); not on the popular list itself
                               new-package: first published 3 days ago (2026-12-10); threshold is 14 days
                               low-downloads: 7 downloads in the last week; threshold is 100
                               no-repo: no source repository link in the registry metadata
                               latest 1.0.0, 1 release, first published 2026-12-10, no repo link, 7 downloads last week
ok     left-padder-demo  npm   no findings
                               latest 1.11.0, 12 releases, first published 2024-10-04, repo git+https://github.com/example/left-padder-demo.git, 48213 downloads last week

3 checked: 1 blocked, 1 warned, 1 ok
```

`--json` prints the same results as JSON. `--command "pip install a b"` checks the packages in a command line.

### Scan a file

```
amagi-pkgcheck scan examples/requirements.txt
```

```
ok     requests            pypi  in the bundled PyPI top list (rank 7); registry not queried
ok     acme-parser-demo    pypi  no findings
WARN   fresh-widget-demo   pypi  new-package: first published 2 days ago (2026-12-11); threshold is 14 days
WARN   mystery-pkg-demo    pypi  no-repo: no source repository link in the registry metadata
BLOCK  requets             pypi  typosquat: one edit away from the popular PyPI package 'requests' (rank 7); not on the popular list itself
                                 new-package: first published 1 day ago (2026-12-12); threshold is 14 days
                                 no-repo: no source repository link in the registry metadata
BLOCK  flask-turbo-helper  pypi  not-found: not on PyPI. If an AI suggested it, the name may be invented (slopsquatting)

6 checked: 2 blocked, 2 warned, 2 ok
note: requirements.txt: skipped 'git+https://example.invalid/some/repo.git#egg=skipped': not a registry package name (URL or path)
```

`scan` detects `requirements*.txt`, `pyproject.toml` (`dependencies`, optional dependencies, dependency groups and `build-system.requires`) and `package.json` (all four dependency sections). Override the detection with `--type`. URLs, paths, git and workspace dependencies are skipped and listed as notes.

## The Claude Code hook

Claude Code runs a PreToolUse hook before a tool call, passes the call as JSON on stdin, and treats exit code 2 as "don't run this, show stderr to the model". `amagi-pkgcheck hook` is that hook for Bash and PowerShell calls.

```
amagi-pkgcheck install-hook
```

prints the settings snippet and writes nothing:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash|PowerShell",
        "hooks": [
          {
            "type": "command",
            "command": "amagi-pkgcheck hook",
            "timeout": 30
          }
        ]
      }
    ]
  }
}
```

To have it merged for you, run `amagi-pkgcheck install-hook --write` (or `--settings PATH` for a project file such as `.claude/settings.json`). It keeps the rest of your settings, saves the old file as `settings.json.bak-pkgcheck`, and running it twice adds nothing. Add `--strict` to write the strict version of the command. Restart Claude Code afterward.

What the hook does with a call:

- It finds installs in the command: `pip install`, `python -m pip install`, `uv add`, `uv pip install`, `npm install` / `npm i`, `pnpm add`, `yarn add`, including after `&&` and `;`, behind `sudo` or `env`, and inside `bash -c` or `pwsh -Command`. `pip install -r reqs.txt` reads that file, relative to the folder Claude Code reports.
- A blocking finding exits 2 with the reason on stderr:

```
amagi-pkgcheck: blocked this install (pip install flask-turbo-helper && python app.py)
  flask-turbo-helper (pypi): not-found: not on PyPI. If an AI suggested it, the name may be invented (slopsquatting)
Check the spelling, or choose a package you have verified. Do not retry the same name. If the package is real (a private package, say), ask the user to allow it: set AMAGI_PKGCHECK_ALLOW=<name> or add it to `allow` in .amagi-pkgcheck.toml.
```

- Warnings go to stderr and the install proceeds (exit 0):

```
amagi-pkgcheck: warning: brand-new-npm-demo (npm) new-package: first published 1 day ago (2026-12-12); threshold is 14 days
amagi-pkgcheck: warning: brand-new-npm-demo (npm) low-downloads: 12 downloads in the last week; threshold is 100
```

- It fails open. If the registry can't be reached, or the input isn't what it expects, the call is allowed with a warning on stderr. A hook that breaks installs whenever your wifi drops would get switched off. The one exception to "needs the network" is the typosquat check, which is offline, so it still blocks.
- Packages are looked up in parallel, and there is a 15 second budget for the whole call. Anything not answered by then counts as unverified.

You can try the hook by hand with the sample payloads:

```
amagi-pkgcheck hook < examples/hook_pip_invented.json    # exit 2
amagi-pkgcheck hook < examples/hook_npm_new.json         # exit 0, two warnings
amagi-pkgcheck hook < examples/hook_clean.json           # exit 0, silent
```

## Allowlist and config

A private package, or a real niche package that looks like a popular one, can be allowed three ways:

```
amagi-pkgcheck check --allow my-private-lib some-pkg        # one run
export AMAGI_PKGCHECK_ALLOW="my-private-lib,@mycorp/*"      # environment, separated by commas or spaces
```

or in `.amagi-pkgcheck.toml` (or `.json`) in the project folder or any parent of it (`examples/amagi-pkgcheck.example.toml`):

```toml
allow = ["my-private-lib", "pypi:some-pkg", "@mycorp/*"]
new_days = 14
min_downloads = 100
strict = false
```

Entries are names or globs. `pypi:` and `npm:` prefixes limit one to an ecosystem. PyPI names are compared the PEP 503 way, so `My_Lib` matches `my-lib`. Precedence is defaults, then the config file, then the environment, then command-line flags.

Other settings: `AMAGI_PKGCHECK_STRICT=1`, `_NEW_DAYS`, `_MIN_DOWNLOADS`, `_TIMEOUT`, `_NO_CACHE=1`, `_CONFIG=path`, `_CACHE_DIR=path`, and `AMAGI_PKGCHECK_DISABLE=1` to turn the hook off. Point it at a mirror or the fake registry with `AMAGI_PKGCHECK_PYPI_URL`, `AMAGI_PKGCHECK_NPM_URL` and `AMAGI_PKGCHECK_NPM_DOWNLOADS_URL`. Registry answers are cached on disk for 6 hours (`--no-cache` skips the cache).

A project config file can allowlist packages, so a repo you have just cloned could allowlist its own bad dependency. If you open untrusted repos with Claude Code, put the allowlist in your own environment instead.

## What it does NOT do

- It is not a vulnerability or malware scanner. It never looks inside a package, never checks versions against advisories, and says nothing about whether a package that passes is safe. A real, old, popular package can still have a vulnerable release, and a malicious release of one is out of scope. Use `pip-audit`, `npm audit` or a similar tool for that.
- **PyPI publishes no download counts through its API,** so there is no low-downloads check for PyPI packages. For PyPI, "almost no users" shows up only as "new" and "no repo". npm's downloads API is used for npm.
- "First published" is the earliest upload time on the registry. A months-old package whose maintainer account was taken over today passes the age check.
- A missing repo link is a hint, not a verdict. Plenty of fine packages leave it out.
- It looks at the names you give it. It does not resolve dependencies, so packages pulled in by other packages aren't checked, and it does not read lockfiles.
- Installs from a URL, path or git are skipped. Installs it can't see in the command text (a variable, `$(...)`, a script that runs pip itself) are skipped too, with a note. It reads the command, so it is no defence against something written to evade it.
- It checks only the default registries' package names. A private index or an `--index-url` is not consulted, so a package that lives only on your private index will look nonexistent. Allowlist it.

### Typosquat list

The typosquat check is offline and uses two bundled name lists, 15,000 PyPI names (the top 15,000 by 30-day downloads, snapshot 2026-10-01, from [hugovk/top-pypi-packages](https://github.com/hugovk/top-pypi-packages), CC BY 4.0) and 17,338 npm names (from [wooorm/npm-high-impact](https://github.com/wooorm/npm-high-impact) 1.13.0, MIT). Provenance and sizes are in `src/amagi_pkgcheck/data/SOURCES.md`. How it works:

- A name on the list is "popular": it is never looked up or flagged.
- Any other name is compared with the first 5,000 entries. One edit (a substitution, insertion, deletion or swap of two neighbouring letters), or a match after folding look-alike characters and separators (`rn` and `m`, `vv` and `w`, `0` and `o`, `1` and `i` and `l`, and dropped `-`, `_`, `.`), is a BLOCK. Names under 4 characters are skipped.
- Coverage is limited by the snapshot: a package that became popular after it, or a typosquat of a package outside the first 5,000, isn't caught.
- It has false positives. Measured on the list itself, 3.5% of the PyPI names ranked 5,001 to 15,000 and 1.4% of the npm names after the first 5,000 sit one edit from a top-5,000 name. Those are real packages, and a real package that is not on the list will be blocked the same way. That's why the block message tells the model to ask you, and why the allowlist exists.

## With amagi-hookguard

[amagi-hookguard](https://github.com/amagilabs/amagi-hookguard) blocks destructive shell commands, secret-file reads and force pushes. amagi-pkgcheck blocks bad installs. They are separate PreToolUse hooks and don't conflict, so you can install both. hookguard's `doctor` checks that your `settings.json` hook wiring is valid, whichever hook it is.

## Development

```
pip install -e .[dev]
pytest
```

The tests run offline. They include an end-to-end run of the real CLI against a fake registry served from a thread, and a test that the hook fails open when the registry is unreachable.

## If this saved you time

If this saved you time, a star helps others find it.

## More from AmagiLabs

- [amagilabs](https://github.com/amagilabs): the rest of the AmagiLabs open-source tools.
- [amagi-hookguard](https://github.com/amagilabs/amagi-hookguard): Claude Code hooks that block destructive commands and secret reads.
- [amagi-watch](https://github.com/amagilabs/amagi-watch): give Claude a video URL and get back a timestamped transcript and key frames.
- [amagi-legal-review-skills](https://github.com/amagilabs/amagi-legal-review-skills): Claude Skills for contract and lease review.

## License

MIT. See [LICENSE](LICENSE).

— Amagi Labs
