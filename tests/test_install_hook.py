import json

from amagi_pkgcheck.cli import main
from amagi_pkgcheck.settings import default_settings_path, hook_entry, snippet


def run(capsys, *args):
    rc = main(["install-hook", *args])
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_default_prints_snippet_and_writes_nothing(capsys, tmp_path):
    rc, out, err = run(capsys)
    assert rc == 0
    data = json.loads(out)
    entry = data["hooks"]["PreToolUse"][0]
    assert entry["matcher"] == "Bash|PowerShell"
    assert entry["hooks"][0] == {"type": "command", "command": "amagi-pkgcheck hook", "timeout": 30}
    assert "Nothing was written" in err
    assert not (tmp_path / "claude-home").exists()


def test_snippet_matches_shipped_example():
    from conftest import EXAMPLES
    assert json.loads(snippet()) == json.loads((EXAMPLES / "settings.snippet.json").read_text())


def test_print_mode_never_touches_a_settings_path(capsys, tmp_path):
    target = tmp_path / "s.json"
    rc, out, _ = run(capsys, "--settings", str(target))
    assert rc == 0 and not target.exists()


def test_write_creates_missing_file(capsys, tmp_path):
    target = tmp_path / "deep" / "settings.json"
    rc, out, _ = run(capsys, "--write", "--settings", str(target))
    assert rc == 0 and "wired" in out
    assert json.loads(target.read_text())["hooks"]["PreToolUse"] == [hook_entry()]
    assert not list(target.parent.glob("*.bak*"))  # nothing to back up


def test_write_merges_and_keeps_everything_else(capsys, tmp_path):
    target = tmp_path / "settings.json"
    original = {
        "permissions": {"allow": ["Bash(ls)"]},
        "env": {"A": "1"},
        "hooks": {
            "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "other-guard hook"}]}],
            "PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "logger"}]}],
        },
    }
    target.write_text(json.dumps(original))
    rc, out, _ = run(capsys, "--write", "--settings", str(target))
    assert rc == 0
    merged = json.loads(target.read_text())
    assert merged["permissions"] == original["permissions"] and merged["env"] == original["env"]
    assert merged["hooks"]["PostToolUse"] == original["hooks"]["PostToolUse"]
    assert merged["hooks"]["PreToolUse"][0] == original["hooks"]["PreToolUse"][0]
    assert merged["hooks"]["PreToolUse"][1] == hook_entry()
    backup = tmp_path / "settings.json.bak-pkgcheck"
    assert json.loads(backup.read_text()) == original and backup.name in out


def test_write_is_idempotent(capsys, tmp_path):
    target = tmp_path / "settings.json"
    target.write_text('{"model": "x"}')
    run(capsys, "--write", "--settings", str(target))
    first = target.read_bytes()
    rc, out, _ = run(capsys, "--write", "--settings", str(target))
    assert rc == 0 and "already wired" in out
    assert target.read_bytes() == first
    assert len(list(tmp_path.glob("settings.json.bak*"))) == 1
    assert len(json.loads(first)["hooks"]["PreToolUse"]) == 1


def test_existing_backup_is_not_overwritten(capsys, tmp_path):
    target = tmp_path / "settings.json"
    (tmp_path / "settings.json.bak-pkgcheck").write_text("older backup")
    target.write_text('{"a": 1}')
    run(capsys, "--write", "--settings", str(target))
    assert (tmp_path / "settings.json.bak-pkgcheck").read_text() == "older backup"
    assert (tmp_path / "settings.json.bak-pkgcheck-2").exists()


def test_invalid_json_is_refused_and_left_alone(capsys, tmp_path):
    target = tmp_path / "settings.json"
    target.write_text("{ this is not json")
    rc, _, err = run(capsys, "--write", "--settings", str(target))
    assert rc == 1 and "not valid JSON" in err
    assert target.read_text() == "{ this is not json"
    assert not list(tmp_path.glob("*.bak*"))


def test_wrong_shapes_are_refused(capsys, tmp_path):
    target = tmp_path / "settings.json"
    for body in ('[1]', '{"hooks": []}', '{"hooks": {"PreToolUse": {}}}'):
        target.write_text(body)
        rc, _, err = run(capsys, "--write", "--settings", str(target))
        assert rc == 1 and err
        assert target.read_text() == body


def test_empty_file_is_treated_as_empty_settings(capsys, tmp_path):
    target = tmp_path / "settings.json"
    target.write_text("")
    rc, _, _ = run(capsys, "--write", "--settings", str(target))
    assert rc == 0 and json.loads(target.read_text())["hooks"]["PreToolUse"]


def test_strict_flag_is_wired_into_the_command(capsys, tmp_path):
    target = tmp_path / "settings.json"
    run(capsys, "--write", "--strict", "--settings", str(target))
    assert json.loads(target.read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == "amagi-pkgcheck hook --strict"


def test_default_path_follows_claude_config_dir(capsys, tmp_path):
    assert default_settings_path() == tmp_path / "claude-home" / "settings.json"
    rc, out, _ = run(capsys, "--write")
    assert rc == 0 and (tmp_path / "claude-home" / "settings.json").exists()


def test_default_path_without_env_is_home_dot_claude(monkeypatch, tmp_path):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert default_settings_path() == tmp_path / ".claude" / "settings.json"
