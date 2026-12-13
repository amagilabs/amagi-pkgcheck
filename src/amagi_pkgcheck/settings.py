"""`install-hook`: print or merge the PreToolUse entry for Claude Code's settings.json."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Optional

MATCHER = "Bash|PowerShell"
HOOK_COMMAND = "amagi-pkgcheck hook"
TIMEOUT_SECONDS = 30


def default_settings_path(env: Optional[dict] = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("CLAUDE_CONFIG_DIR")
    return (Path(base) if base else Path.home() / ".claude") / "settings.json"


def hook_entry(strict: bool = False) -> dict:
    cmd = HOOK_COMMAND + (" --strict" if strict else "")
    return {"matcher": MATCHER, "hooks": [{"type": "command", "command": cmd, "timeout": TIMEOUT_SECONDS}]}


def snippet(strict: bool = False) -> str:
    return json.dumps({"hooks": {"PreToolUse": [hook_entry(strict)]}}, indent=2)


def _has_entry(pre: list) -> bool:
    for ent in pre:
        if not isinstance(ent, dict):
            continue
        for h in ent.get("hooks") or []:
            c = h.get("command") if isinstance(h, dict) else None
            if isinstance(c, str) and "amagi-pkgcheck" in c and " hook" in c:
                return True
    return False


class SettingsError(Exception):
    pass


def merge_into(data: dict, strict: bool = False) -> bool:
    """Add the entry to `data` in place. Return False if it was already there."""
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise SettingsError('"hooks" in the settings file is not an object')
    pre = hooks.setdefault("PreToolUse", [])
    if not isinstance(pre, list):
        raise SettingsError('"hooks.PreToolUse" in the settings file is not a list')
    if _has_entry(pre):
        return False
    pre.append(hook_entry(strict))
    return True


def write_settings(path: Path, strict: bool = False) -> str:
    """Merge into `path` (created if missing). Returns a one-line description of what happened."""
    path = Path(path)
    data: dict = {}
    existed = path.exists()
    if existed:
        try:
            text = path.read_text(encoding="utf-8-sig")
            data = json.loads(text) if text.strip() else {}
        except (OSError, ValueError) as e:
            raise SettingsError(f"{path} is not valid JSON ({e}); left untouched") from None
        if not isinstance(data, dict):
            raise SettingsError(f"{path} does not contain a JSON object; left untouched")
    changed = merge_into(data, strict)
    if not changed:
        return f"already wired: {path} has an amagi-pkgcheck PreToolUse hook; nothing changed"
    backup = None
    if existed and path.stat().st_size > 0:
        backup = path.with_name(path.name + ".bak-pkgcheck")
        n = 1
        while backup.exists():
            n += 1
            backup = path.with_name(f"{path.name}.bak-pkgcheck-{n}")
        shutil.copy2(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    msg = f"wired amagi-pkgcheck into {path} (PreToolUse, matcher {MATCHER!r})"
    if backup:
        msg += f"; previous file saved as {backup.name}"
    return msg
