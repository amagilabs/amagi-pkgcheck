"""Find the packages an install command or a manifest asks for.

Everything here is offline and conservative: anything that is not clearly "a name from the
public registry" (git URLs, local paths, workspace links, shell variables, custom indexes) is
skipped and reported in `notes` instead of being checked.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from .models import NPM, PYPI, Req
from .shell import Tok, tokenize

MAX_FILE_DEPTH = 5


@dataclass
class ParseResult:
    reqs: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def add(self, req: Req) -> None:
        if all((r.ecosystem, r.key) != (req.ecosystem, req.key) for r in self.reqs):
            self.reqs.append(req)

    def extend(self, other: "ParseResult") -> None:
        for r in other.reqs:
            self.add(r)
        self.notes.extend(other.notes)


# ------------------------------------------------------------------ single specs

_PIP_SPEC = re.compile(r"^([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*(\[[^\]]*\])?\s*(.*)$", re.S)
_ARCHIVE = re.compile(r"\.(whl|zip|tar\.gz|tgz|tar|tar\.bz2|tar\.xz|egg)$", re.I)
_NPM_NAME = re.compile(r"^(?:@[A-Za-z0-9~][A-Za-z0-9._~-]*/)?[A-Za-z0-9~][A-Za-z0-9._~-]*$")
_NPM_NONREGISTRY = (
    "file:", "link:", "workspace:", "portal:", "git+", "git:", "github:", "gitlab:", "bitbucket:", "gist:",
    "http:", "https:", "ssh:", "catalog:", "patch:", "jsr:", "exec:",
)


def parse_pip_spec(spec: str):
    """Return (name, version_spec, None) or (None, None, reason_skipped)."""
    s = spec.strip()
    if not s:
        return None, None, "empty"
    m = _PIP_SPEC.match(s)
    if not m or "://" in s.split(";")[0].split(" @ ")[0]:
        return None, None, "not a registry package name (URL or path)"
    name, extras, rest = m.group(1), m.group(2), m.group(3).strip()
    if _ARCHIVE.search(name):
        return None, None, "local archive"
    if rest.startswith("@"):
        return None, None, "direct URL reference"
    if rest and rest[0] not in "<>=!~(;,":
        return None, None, "not a registry package name (URL or path)"
    return name, (rest.split(";")[0].strip()), None


def parse_npm_spec(spec: str):
    """Parse `name`, `name@range`, `@scope/name@range`, `alias@npm:real@range`.
    Return (name, version_spec, None) or (None, None, reason_skipped)."""
    s = spec.strip()
    if not s:
        return None, None, "empty"
    if s.startswith(_NPM_NONREGISTRY) or s[0] in "./~" or "://" in s or re.search(r"\.(tgz|tar\.gz|tar|zip)$", s):
        return None, None, "not a registry package (URL, path, git or workspace)"
    if s.startswith("@"):
        m = re.match(r"^(@[^/@]+/[^/@]+)(?:@(.*))?$", s)
        if not m:
            return None, None, "not a valid scoped name"
        name, ver = m.group(1), m.group(2) or ""
    else:
        name, _, ver = s.partition("@")
    if ver.startswith("npm:"):
        return parse_npm_spec(ver[4:])
    if ver.startswith(_NPM_NONREGISTRY):
        return None, None, "not a registry package (URL, path, git or workspace)"
    if "/" in ver and not re.match(r"^[\d^~<>=*xX|. -]", ver):
        return None, None, "GitHub shorthand"
    if not _NPM_NAME.match(name):
        return None, None, "not a valid npm package name"
    return name, ver, None


# ------------------------------------------------------------------ command parsing

_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SKIP_WORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "time", "exec", "command", "builtin",
               "nohup", "setsid"}
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
_PIP_LONG = {
    "--requirement", "--constraint", "--index-url", "--extra-index-url", "--find-links", "--target", "--prefix",
    "--root", "--python", "--python-version", "--platform", "--implementation", "--abi", "--only-binary",
    "--no-binary", "--progress-bar", "--cache-dir", "--log", "--proxy", "--retries", "--timeout", "--exists-action",
    "--trusted-host", "--cert", "--client-cert", "--src", "--build", "--config-settings", "--global-option",
    "--install-option", "--upgrade-strategy", "--report", "--use-feature", "--use-deprecated", "--root-user-action",
    "--requirements", "--default-index", "--index", "--index-strategy", "--group", "--optional", "--extra",
    "--marker", "--directory", "--project", "--config-file", "--color", "--link-mode", "--resolution",
    "--prerelease", "--exclude-newer", "--reinstall-package", "--upgrade-package", "--no-binary-package",
    "--no-build-package", "--keyring-provider", "--bounds", "--branch", "--tag", "--rev", "--package", "--script",
    "--refresh-package", "--fork-strategy", "--python-platform", "--override", "--build-constraint",
    "--source", "--with", "--lock-file", "--pip-args", "--suffix", "--preinstall", "--editable-path",
}
_TOOLS = {
    # tool: (long options that take a value, short options that take a value)
    "pip": (_PIP_LONG | {"--editable"}, set("rceifCtb")),
    "uv": (_PIP_LONG, set("rceifCpPmb")),
    "pipx": (_PIP_LONG, set()),
    "poetry": (_PIP_LONG | {"--python"}, set("GE")),
    "pdm": (_PIP_LONG | {"--editable"}, set("GerC")),
    "npm": (
        {"--prefix", "--registry", "--workspace", "--cache", "--userconfig", "--globalconfig", "--loglevel",
         "--omit", "--include", "--install-strategy", "--tag", "--otp", "--scope", "--before", "--cwd", "--dir",
         "--filter", "--save-prefix", "--cafile", "--ca", "--proxy", "--https-proxy", "--fetch-retries", "--registry"},
        set("wCF"),
    ),
}
_TOOLS["pnpm"] = _TOOLS["yarn"] = _TOOLS["bun"] = _TOOLS["npm"]
_NPM_VERBS = {"install", "i", "add", "in", "ins", "inst", "insta", "instal", "isnt", "isnta", "isntal", "isntall"}
_PYPI_HOSTS = {"pypi.org", "files.pythonhosted.org"}
_NPM_HOSTS = {"registry.npmjs.org", "registry.yarnpkg.com"}


def _split_opts(args: list, long_val: set, short_val: set):
    pos: list = []
    opts: list = []
    i = 0
    while i < len(args):
        t = args[i].text
        if t == "--":
            pos.extend(args[i + 1:])
            break
        if t.startswith("--"):
            if "=" in t:
                k, v = t.split("=", 1)
                opts.append((k, v))
            elif t in long_val and i + 1 < len(args):
                opts.append((t, args[i + 1].text))
                i += 1
            else:
                opts.append((t, None))
        elif t.startswith("-") and len(t) > 1:
            letters = t[1:]
            for j, ch in enumerate(letters):
                if ch in short_val:
                    rest = letters[j + 1:]
                    if rest:
                        val = rest
                    elif i + 1 < len(args):
                        val = args[i + 1].text
                        i += 1
                    else:
                        val = None
                    opts.append(("-" + ch, val))
                    break
                opts.append(("-" + ch, None))
        else:
            pos.append(args[i])
        i += 1
    return pos, opts


def _is_default_index(url: str, hosts: set) -> bool:
    try:
        return (urlparse(url).hostname or "").lower() in hosts
    except ValueError:
        return False


def _base(word: str) -> str:
    b = re.split(r"[\\/]", word)[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", b)


def _strip_prefix(toks: list) -> list:
    i = 0
    while i < len(toks):
        t = toks[i].text
        b = _base(t)
        if t in _SKIP_WORDS or _ASSIGN.match(t):
            i += 1
        elif b in ("sudo", "doas"):
            i += 1
            while i < len(toks) and toks[i].text.startswith("-") and toks[i].text != "--":
                flag = toks[i].text
                i += 1
                if flag in ("-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U", "--user", "--group") and i < len(toks):
                    i += 1
        elif b == "env":
            i += 1
            while i < len(toks) and (toks[i].text.startswith("-") or _ASSIGN.match(toks[i].text)):
                flag = toks[i].text
                i += 1
                if flag in ("-u", "-C", "-S", "--unset", "--chdir") and i < len(toks):
                    i += 1
        elif b == "timeout":
            i += 1
            while i < len(toks) and toks[i].text.startswith("-"):
                i += 1
            i += 1  # the duration
        else:
            break
    return toks[i:]


def _resolve(path: str, cwd: Optional[Path]) -> Path:
    p = Path(os.path.expanduser(path))
    return p if p.is_absolute() or cwd is None else Path(cwd) / p


def _add_pip_specs(res: ParseResult, specs: list, source: str, eco_note: str = "") -> None:
    for t in specs:
        if t.dynamic:
            res.notes.append(f"skipped {t.text!r}: shell variable or substitution, value unknown until run time")
            continue
        name, spec, why = parse_pip_spec(t.text)
        if why:
            res.notes.append(f"skipped {t.text!r}: {why}")
        else:
            res.add(Req(PYPI, name, spec or "", source))


def _add_npm_specs(res: ParseResult, specs: list, source: str) -> None:
    for t in specs:
        if t.dynamic:
            res.notes.append(f"skipped {t.text!r}: shell variable or substitution, value unknown until run time")
            continue
        name, spec, why = parse_npm_spec(t.text)
        if why:
            res.notes.append(f"skipped {t.text!r}: {why}")
        else:
            res.add(Req(NPM, name, spec or "", source))


def _python_install(tool: str, args: list, cwd, res: ParseResult, depth: int) -> None:
    long_val, short_val = _TOOLS[tool]
    pos, opts = _split_opts(args, long_val, short_val)
    texts = [p.text for p in pos]
    specs: list = []
    if tool in ("pip", "pipx"):
        if texts[:1] == ["install"]:
            specs = pos[1:]
        else:
            return
    elif tool == "uv":
        if texts[:2] == ["pip", "install"]:
            specs = pos[2:]
        elif texts[:1] == ["add"]:
            specs = pos[1:]
        elif texts[:2] == ["tool", "install"]:
            specs = pos[2:]
        else:
            return
    else:  # poetry, pdm
        if texts[:1] == ["add"]:
            specs = pos[1:]
        else:
            return
    names = {k for k, _ in opts}
    for k, v in opts:
        if k in ("-i", "--index-url", "--default-index") and v and not _is_default_index(v, _PYPI_HOSTS):
            res.notes.append(f"not checked: custom index {v} (PyPI answers would be wrong for private packages)")
            return
    if names & {"--no-index", "--git", "--path"}:
        res.notes.append("not checked: --no-index/--git/--path installs do not come from PyPI")
        return
    for k, v in opts:
        if k in ("-r", "--requirement", "--requirements") and v:
            if depth > MAX_FILE_DEPTH:
                continue
            p = _resolve(v, cwd)
            if v == "-":
                res.notes.append("skipped -r - (requirements on stdin)")
            else:
                res.extend(parse_requirements_file(p, depth=depth + 1))
    _add_pip_specs(res, specs, "command")


def _npm_install(tool: str, args: list, res: ParseResult) -> None:
    long_val, short_val = _TOOLS[tool]
    pos, opts = _split_opts(args, long_val, short_val)
    texts = [p.text for p in pos]
    if not texts:
        return
    if tool == "yarn":
        if texts[0] == "add":
            specs = pos[1:]
        elif texts[0] == "global" and texts[1:2] == ["add"]:
            specs = pos[2:]
        else:
            return
    elif tool == "pnpm":
        if texts[0] not in ("add", "install", "i"):
            return
        specs = pos[1:]
    elif tool == "bun":
        if texts[0] not in ("add", "a", "install", "i"):
            return
        specs = pos[1:]
    else:
        if texts[0] not in _NPM_VERBS:
            return
        specs = pos[1:]
    for k, v in opts:
        if k == "--registry" and v and not _is_default_index(v, _NPM_HOSTS):
            res.notes.append(f"not checked: custom registry {v}")
            return
    _add_npm_specs(res, specs, "command")


def _segment(toks: list, cwd, res: ParseResult, powershell: bool, depth: int) -> None:
    toks = _strip_prefix(toks)
    if not toks:
        return
    prog = _base(toks[0].text)
    args = toks[1:]
    if prog in _SHELLS and depth < 3:
        for i, t in enumerate(args):
            if re.fullmatch(r"-[a-zA-Z]*c", t.text) and i + 1 < len(args):
                if args[i + 1].dynamic:
                    res.notes.append("skipped: script passed to a shell contains a variable or substitution")
                else:
                    res.extend(extract_installs(args[i + 1].text, cwd, powershell=False, _depth=depth + 1))
                return
        return
    if prog in ("powershell", "pwsh") and depth < 3:
        for i, t in enumerate(args):
            if t.text.lower() in ("-command", "-c") and i + 1 < len(args):
                res.extend(extract_installs(" ".join(a.text for a in args[i + 1:]), cwd, powershell=True, _depth=depth + 1))
                return
        return
    if re.fullmatch(r"pip(\d+(\.\d+)?)?", prog):
        _python_install("pip", args, cwd, res, depth)
    elif re.fullmatch(r"(python|py|pypy)(\d+(\.\d+)*)?", prog):
        skip_next = False
        for i, t in enumerate(args):
            if skip_next:
                skip_next = False
                continue
            if t.text in ("-X", "-W"):
                skip_next = True
                continue
            if t.text == "-m" and i + 1 < len(args) and re.fullmatch(r"pip(\d+(\.\d+)?)?", args[i + 1].text):
                _python_install("pip", args[i + 2:], cwd, res, depth)
                return
            if t.text == "-m" and i + 1 < len(args) and args[i + 1].text == "uv":
                _python_install("uv", args[i + 2:], cwd, res, depth)
                return
            if not t.text.startswith("-"):
                return
    elif prog in ("uv", "pipx", "poetry", "pdm"):
        _python_install(prog, args, cwd, res, depth)
    elif prog in ("npm", "pnpm", "yarn", "bun"):
        _npm_install(prog, args, res)


def extract_installs(command: str, cwd=None, powershell: bool = False, _depth: int = 0) -> ParseResult:
    """Every registry package named by install commands inside `command`."""
    res = ParseResult()
    cwd = Path(cwd) if cwd else None
    for toks in tokenize(command, powershell=powershell):
        _segment(toks, cwd, res, powershell, _depth)
    return res


# ------------------------------------------------------------------ files

_REQ_OPT_VAL = {"-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-i", "--index-url",
                "--extra-index-url", "-f", "--find-links", "--trusted-host", "--only-binary", "--no-binary",
                "--use-feature", "--prefer-binary"}


def parse_requirements_file(path: Path, depth: int = 0, _seen: Optional[set] = None) -> ParseResult:
    res = ParseResult()
    path = Path(path)
    seen = _seen if _seen is not None else set()
    try:
        rp = path.resolve()
        if rp in seen:
            return res
        seen.add(rp)
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        res.notes.append(f"could not read {path}: {e.__class__.__name__}")
        return res
    parsed = _parse_requirements_text(text, path, depth, seen)
    res.extend(parsed)
    return res


def _parse_requirements_text(text: str, path: Path, depth: int, seen: set) -> ParseResult:
    res = ParseResult()
    lines: list = []
    cur = ""
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.endswith("\\"):
            cur += line[:-1] + " "
            continue
        lines.append(cur + line)
        cur = ""
    if cur:
        lines.append(cur)
    source = path.name
    private = False
    found: list = []
    for line in lines:
        line = re.sub(r"(^|\s)#.*$", "", line).strip()
        if not line:
            continue
        if line.startswith("-"):
            m = re.match(r"^(-[A-Za-z]|--[A-Za-z][\w-]*)(?:[=\s]+(.*))?$", line)
            opt, val = (m.group(1), (m.group(2) or "").strip()) if m else (line, "")
            if opt in ("-r", "--requirement") and val:
                if depth < MAX_FILE_DEPTH:
                    res.extend(parse_requirements_file(path.parent / val, depth + 1, seen))
            elif opt in ("-i", "--index-url") and val and not _is_default_index(val, _PYPI_HOSTS):
                private = True
            elif opt == "--no-index":
                private = True
            continue
        line = re.split(r"\s--[A-Za-z]", line)[0]
        name, spec, why = parse_pip_spec(line)
        if why:
            res.notes.append(f"{source}: skipped {line!r}: {why}")
        else:
            found.append(Req(PYPI, name, spec or "", source))
    if private:
        res.notes.append(f"{source}: custom index configured, packages in this file not checked")
    else:
        for r in found:
            res.add(r)
    return res


def _dep_str_list(items, source: str, res: ParseResult, skip: set) -> None:
    for item in items or []:
        if not isinstance(item, str):
            continue  # e.g. {include-group = "x"}
        name, spec, why = parse_pip_spec(item)
        if why:
            res.notes.append(f"{source}: skipped {item!r}: {why}")
        elif re.sub(r"[-_.]+", "-", name).lower() in skip:
            res.notes.append(f"{source}: skipped {name!r}: configured with a non-PyPI source")
        else:
            res.add(Req(PYPI, name, spec or "", source))


def _poetry_table(tbl, source: str, res: ParseResult) -> None:
    if not isinstance(tbl, dict):
        return
    for name, val in tbl.items():
        if name.lower() == "python":
            continue
        parts = val if isinstance(val, list) else [val]
        if any(isinstance(p, dict) and set(p) & {"git", "path", "url", "source", "develop"} for p in parts):
            res.notes.append(f"{source}: skipped {name!r}: git/path/url/custom-source dependency")
            continue
        spec = val if isinstance(val, str) else ""
        res.add(Req(PYPI, name, spec, source))


def parse_pyproject(path: Path) -> ParseResult:
    res = ParseResult()
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        res.notes.append(f"could not read {path}: {e}")
        return res
    src = path.name
    tool = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    uv = tool.get("uv") if isinstance(tool.get("uv"), dict) else {}
    skip: set = set()
    sources = uv.get("sources")
    if isinstance(sources, dict):
        for n, v in sources.items():
            parts = v if isinstance(v, list) else [v]
            if any(isinstance(p, dict) and set(p) & {"git", "path", "url", "workspace", "index"} for p in parts):
                skip.add(re.sub(r"[-_.]+", "-", n).lower())
    poetry = tool.get("poetry") if isinstance(tool.get("poetry"), dict) else {}
    if uv.get("index") or poetry.get("source"):
        res.notes.append(f"{src}: a custom package index is configured; 'not found' results for private packages are expected")
    proj = data.get("project") if isinstance(data.get("project"), dict) else {}
    _dep_str_list(proj.get("dependencies"), src, res, skip)
    opt = proj.get("optional-dependencies")
    if isinstance(opt, dict):
        for items in opt.values():
            _dep_str_list(items, src, res, skip)
    groups = data.get("dependency-groups")
    if isinstance(groups, dict):
        for items in groups.values():
            _dep_str_list(items, src, res, skip)
    bs = data.get("build-system") if isinstance(data.get("build-system"), dict) else {}
    _dep_str_list(bs.get("requires"), src, res, skip)
    _dep_str_list(uv.get("dev-dependencies"), src, res, skip)
    pdm = tool.get("pdm") if isinstance(tool.get("pdm"), dict) else {}
    if isinstance(pdm.get("dev-dependencies"), dict):
        for items in pdm["dev-dependencies"].values():
            _dep_str_list(items, src, res, skip)
    _poetry_table(poetry.get("dependencies"), src, res)
    _poetry_table(poetry.get("dev-dependencies"), src, res)
    pg = poetry.get("group")
    if isinstance(pg, dict):
        for g in pg.values():
            if isinstance(g, dict):
                _poetry_table(g.get("dependencies"), src, res)
    return res


def parse_package_json(path: Path) -> ParseResult:
    res = ParseResult()
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        res.notes.append(f"could not read {path}: {e}")
        return res
    if not isinstance(data, dict):
        res.notes.append(f"{path.name}: top level is not an object")
        return res
    for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        deps = data.get(key)
        if not isinstance(deps, dict):
            continue
        for name, rng in deps.items():
            rng = rng if isinstance(rng, str) else ""
            if rng.startswith("npm:"):
                real, spec, why = parse_npm_spec(rng[4:])
            elif rng.startswith(_NPM_NONREGISTRY) or "/" in rng and not re.match(r"^[\d^~<>=*xX|. -]", rng) or rng.endswith((".tgz", ".tar.gz")):
                real, spec, why = None, None, "not a registry package (URL, path, git or workspace)"
            else:
                real, spec, why = (name, rng, None) if _NPM_NAME.match(name) else (None, None, "not a valid npm package name")
            if why:
                res.notes.append(f"{path.name}: skipped {name!r}: {why}")
            else:
                res.add(Req(NPM, real, spec or "", path.name))
    return res


def detect_file_kind(path: Path) -> Optional[str]:
    n = Path(path).name.lower()
    if n == "package.json":
        return "package-json"
    if n == "pyproject.toml":
        return "pyproject"
    if n.endswith((".txt", ".in")) or n.startswith("requirements"):
        return "requirements"
    return None


def scan_file(path: Path, kind: Optional[str] = None) -> ParseResult:
    kind = kind or detect_file_kind(path)
    if kind == "package-json":
        return parse_package_json(path)
    if kind == "pyproject":
        return parse_pyproject(path)
    if kind == "requirements":
        return parse_requirements_file(path)
    raise ValueError(f"cannot tell what kind of file {path} is; use --type requirements|pyproject|package-json")
