import pytest

from amagi_pkgcheck.parsers import extract_installs
from amagi_pkgcheck.shell import tokenize


def names(command, cwd=None, powershell=False):
    r = extract_installs(command, cwd=cwd, powershell=powershell)
    return [(q.ecosystem, q.name) for q in r.reqs]


@pytest.mark.parametrize("command,expected", [
    ("pip install requests", [("pypi", "requests")]),
    ("pip install requests[security]>=2", [("pypi", "requests")]),
    ("pip install 'requests[security]>=2,<3' flask==2.0", [("pypi", "requests"), ("pypi", "flask")]),
    ('pip install "numpy >= 1.2"', [("pypi", "numpy")]),
    ("python -m pip install -U foo", [("pypi", "foo")]),
    ("python3.12 -m pip install foo", [("pypi", "foo")]),
    ("py -m pip install foo", [("pypi", "foo")]),
    ("python -X dev -m pip install foo", [("pypi", "foo")]),
    ("python script.py -m pip install foo", []),
    ("pip3 install --user foo", [("pypi", "foo")]),
    ("pip.exe install foo", [("pypi", "foo")]),
    ("/usr/bin/pip install foo", [("pypi", "foo")]),
    ("pip --disable-pip-version-check install foo", [("pypi", "foo")]),
    ("sudo pip install foo", [("pypi", "foo")]),
    ("sudo -H -u bob pip install foo", [("pypi", "foo")]),
    ("FOO=1 BAR=2 pip install foo", [("pypi", "foo")]),
    ("env FOO=1 pip install foo", [("pypi", "foo")]),
    ("time pip install foo", [("pypi", "foo")]),
    ("uv add httpx", [("pypi", "httpx")]),
    ("uv add --dev pytest ruff", [("pypi", "pytest"), ("pypi", "ruff")]),
    ("uv add 'foo>=1' --group dev", [("pypi", "foo")]),
    ("uv pip install foo bar", [("pypi", "foo"), ("pypi", "bar")]),
    ("uv --quiet pip install foo", [("pypi", "foo")]),
    ("uv run pytest", []),
    ("pipx install somecli", [("pypi", "somecli")]),
    ("poetry add rich", [("pypi", "rich")]),
    ("npm install lodash", [("npm", "lodash")]),
    ("npm i -g typescript", [("npm", "typescript")]),
    ("npm install --save-dev @types/node@20", [("npm", "@types/node")]),
    ("npm add left-pad", [("npm", "left-pad")]),
    ("npm i @scope/pkg@^1.2.3 other@latest", [("npm", "@scope/pkg"), ("npm", "other")]),
    ("npm install --prefix ./sub foo", [("npm", "foo")]),
    ("npm install --omit dev foo", [("npm", "foo")]),
    ("npm -g install foo", [("npm", "foo")]),
    ("pnpm add -D vite", [("npm", "vite")]),
    ("pnpm --filter web add zod", [("npm", "zod")]),
    ("pnpm i foo", [("npm", "foo")]),
    ("yarn add react@18", [("npm", "react")]),
    ("yarn global add foo", [("npm", "foo")]),
    ("bun add hono", [("npm", "hono")]),
    ("cd app && pip install a && npm i b; pip install c | tee log",
     [("pypi", "a"), ("npm", "b"), ("pypi", "c")]),
    ("pip install a\npip install b", [("pypi", "a"), ("pypi", "b")]),
    ("pip install a || pip install b", [("pypi", "a"), ("pypi", "b")]),
    ("(cd x; pip install a)", [("pypi", "a")]),
    ("bash -c 'pip install a && npm i b'", [("pypi", "a"), ("npm", "b")]),
    ('sh -lc "npm i b"', [("npm", "b")]),
    ("pip install foo 2>&1 | tail -3", [("pypi", "foo")]),
    ("pip install foo > /dev/null", [("pypi", "foo")]),
    ("pip install foo # pip install ignored", [("pypi", "foo")]),
    ("pip install --target /tmp/x foo", [("pypi", "foo")]),
    ("pip install -t /tmp/x foo", [("pypi", "foo")]),
    ("pip install -c constraints.txt foo", [("pypi", "foo")]),
    ("pip install --index-url https://pypi.org/simple foo", [("pypi", "foo")]),
    ("pip install --extra-index-url https://private.example/simple foo", [("pypi", "foo")]),
    ("pip install foo foo FOO", [("pypi", "foo")]),
    ("pip install Foo_Bar foo-bar", [("pypi", "Foo_Bar")]),
    # things that are not installs
    ("pip list", []),
    ("pip uninstall foo", []),
    ("pip freeze > r.txt", []),
    ("npm run build", []),
    ("npm install", []),
    ("npm ci", []),
    ("echo pip install foo", []),
    ("git commit -m 'pip install foo'", []),
    ("ls -la", []),
    ("", []),
])
def test_install_commands(command, expected):
    assert names(command) == expected


@pytest.mark.parametrize("command", [
    "pip install .",
    "pip install -e .",
    "pip install -e ../lib",
    "pip install ./dist/foo-1.0-py3-none-any.whl",
    "pip install foo-1.0.tar.gz",
    "pip install git+https://example.invalid/x.git",
    "pip install https://example.invalid/x.zip",
    "pip install 'foo @ https://example.invalid/foo.zip'",
    "pip install /abs/path/pkg",
    "pip install C:\\libs\\pkg",
    "pip install $PKG",
    "pip install $(cat reqs.txt)",
    "pip install `cat reqs.txt`",
    'pip install "$PKG"',
    "npm i ./local",
    "npm i ../local",
    "npm i github:user/repo",
    "npm i user/repo",
    "npm i git+https://example.invalid/x.git",
    "npm i foo@file:../x",
    "npm i foo@github:user/repo",
    "npm i ./pkg.tgz",
    "npm i https://example.invalid/pkg.tgz",
    "pnpm add workspace:*",
    "pip install --no-index foo",
    "pip install --index-url https://private.example/simple foo",
    "pip install -i https://private.example/simple foo",
    "uv pip install --default-index https://private.example/simple foo",
    "npm i --registry https://npm.private.example foo",
    "npm i --registry=https://npm.private.example foo",
    "uv add --git https://example.invalid/x.git foo",
])
def test_skipped_not_checked(command):
    assert names(command) == []


def test_skips_leave_a_note():
    r = extract_installs("pip install $PKG git+https://example.invalid/x.git real-one")
    assert [q.name for q in r.reqs] == ["real-one"]
    assert len(r.notes) == 2
    assert any("variable" in n for n in r.notes)


def test_custom_index_note_names_the_index():
    r = extract_installs("pip install --index-url https://private.example/simple foo")
    assert r.reqs == [] and "private.example" in r.notes[0]


def test_alias_checks_the_real_package():
    assert names("npm i alias@npm:real-pkg@^1") == [("npm", "real-pkg")]
    assert names("npm i alias@npm:@scope/real@2") == [("npm", "@scope/real")]


def test_version_spec_is_kept():
    r = extract_installs("pip install 'requests[security]>=2,<3' && npm i lodash@4.17.21")
    assert [q.spec for q in r.reqs] == [">=2,<3", "4.17.21"]


def test_requirements_flag_reads_the_file(tmp_path):
    (tmp_path / "reqs.txt").write_text("alpha\nbeta==1.0\n")
    assert names("pip install -r reqs.txt gamma", cwd=tmp_path) == [
        ("pypi", "alpha"), ("pypi", "beta"), ("pypi", "gamma")]
    assert names("pip install --requirement=reqs.txt", cwd=tmp_path) == [("pypi", "alpha"), ("pypi", "beta")]
    assert names("uv add -r reqs.txt", cwd=tmp_path) == [("pypi", "alpha"), ("pypi", "beta")]


def test_requirements_flag_missing_file_is_a_note(tmp_path):
    r = extract_installs("pip install -r nope.txt", cwd=tmp_path)
    assert r.reqs == [] and "nope.txt" in r.notes[0]


def test_powershell_keeps_backslashes_and_splits_on_semicolon():
    toks = tokenize(r"pip install -r C:\proj\req.txt; npm i foo", powershell=True)
    assert [t.text for t in toks[0]] == ["pip", "install", "-r", r"C:\proj\req.txt"]
    assert names("pip install a; npm i b", powershell=True) == [("pypi", "a"), ("npm", "b")]
    assert names("pwsh -Command \"pip install a\"") == [("pypi", "a")]


def test_tokenizer_quotes_escapes_and_dynamic():
    seg = tokenize("a 'b c' \"d e\" f\\ g $HOME \"x$y\" ok")[0]
    assert [(t.text, t.dynamic) for t in seg] == [
        ("a", False), ("b c", False), ("d e", False), ("f g", False), ("$HOME", True), ("x$y", True), ("ok", False)]


def test_tokenizer_redirections_dropped():
    seg = tokenize("cmd arg 2>&1 >out.txt >> log.txt <in.txt last")[0]
    assert [t.text for t in seg] == ["cmd", "arg", "last"]


def test_tokenizer_line_continuation():
    seg = tokenize("pip install \\\n  foo \\\n  bar")[0]
    assert [t.text for t in seg] == ["pip", "install", "foo", "bar"]


def test_unterminated_quote_does_not_crash():
    assert names("pip install 'foo") == [("pypi", "foo")]
    assert names('pip install "foo') == [("pypi", "foo")]
