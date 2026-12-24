"""The language backends: which one reads a file, what each can do, and what they share (`asbuilt.langs`)."""

import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from asbuilt import arrivals, astdiff, coverage, install, langs, symbols as sy
from asbuilt.langs import configkeys, python, typescript

PY, TS, KEYS = python.BACKEND, typescript.BACKEND, configkeys.BACKEND
PY_MATCHES = python.member_matches


@pytest.mark.unit
@pytest.mark.parametrize("path, backend, code, can", [
    ("src/a.py", PY, True, {"api_surface"}),
    ("a.b/c.py", PY, True, {"api_surface"}),
    ("web/a.ts", TS, True, {"linking", "whole_file", "api_surface"}),
    ("web/types.d.ts", TS, True, {"linking", "whole_file", "api_surface"}),
    ("web/Card.astro", TS, True, {"linking", "whole_file", "api_surface"}),
    ("eslint.config.mjs", TS, True, {"linking", "whole_file", "api_surface"}),
    ("package.json", KEYS, False, {"keyed"}),
    ("wrangler.jsonc", KEYS, False, {"keyed"}),
    ("pyproject.toml", KEYS, False, {"keyed"}),
    ("README.md", None, False, set()),
    ("Makefile", None, False, set()),
    ("src/py", None, False, set()),
    ("pkg.py/README", None, False, set()),
    ("", None, False, set()),
])
def test_which_backend_reads_a_file_and_what_it_can(path, backend, code, can):
    assert langs.backend_for(path) is backend and langs.is_code(path) is code
    for ability in ("linking", "whole_file", "keyed", "api_surface"):
        assert getattr(langs, ability)(path) is (backend if ability in can else None), ability


@pytest.mark.unit
@pytest.mark.parametrize("path, qualname, kind, target", [
    ("src/a.py", "Box.area", langs.METHOD, "src/a.py#Box"),
    ("src/a.py", "LIMIT", langs.CONSTANT, "src/a.py"),  # drift can't fingerprint a Python constant
    ("src/a.py", "", langs.FILE, "src/a.py"),
    ("src/a.ts", "LIMIT", langs.CONSTANT, "src/a.ts#LIMIT"),
    ("src/a.ts", "default", langs.FUNCTION, "src/a.ts"),
    ("src/a.tsx", "Card", langs.FUNCTION, "src/a.tsx"),  # nor anything in a file with JSX
    ("src/Card.astro", "default", langs.COMPONENT, "src/Card.astro"),
    ("package.json", "scripts.build", langs.KEY, "package.json"),
    ("notes.txt", "", langs.FILE, "notes.txt"),
])
def test_what_drift_is_asked_to_watch(path, qualname, kind, target):
    assert langs.Symbol(path, qualname, kind).drift_target == target


@pytest.mark.unit
@pytest.mark.parametrize("path, module", [
    ("src/pkg/facility/remote.py", "pkg/facility/remote"), ("web/src/components/index.ts", "components"),
    ("src/pkg/index.py", "pkg/index"), ("lib/x.test.tsx", "lib/x.test"), ("package.json", "package.json"),
])
def test_the_module_a_symbol_is_in(path, module):
    assert langs.Symbol(path, "x", langs.FUNCTION).module == module


@pytest.mark.unit
@pytest.mark.parametrize("path, excluded", [
    ("tools/a.py", False), ("tools/a.ts", True), ("tools/wrangler.jsonc", True), ("tools/data.json", False),
    ("tests/a.py", True), ("docs/a.md", True), ("web/a.test.ts", True), ("tmp-find.mjs", True), ("tmp-find.py", False),
    ("conftest.py", True), (".github/ci.yml", True), ("src/a.py", False),
])
def test_what_is_not_the_code(path, excluded):
    """Folders such as `tools/` and `public/` are left out in JS/TS projects only."""
    assert sy.is_excluded(path) is excluded


@pytest.mark.unit
@pytest.mark.parametrize("path, scheme, source, qualname, again", [
    ("a.py", "py3:", "def f(x):\n    return x\n", "f", "def f(x):  # same\n    return x\n"),
    ("a.ts", "ts1:", "export const f = (x: number) => x;\n", "f", "// same\nexport const f = (x: number) =>\n  x;\n"),
    ("a.toml", "json1:", "[tool]\nx = 1\n", "tool.x", "tool = {x = 1}  # same\n"),
])
def test_every_backend_keeps_the_same_promises(path, scheme, source, qualname, again):
    b = langs.backend_for(path)
    h = b.member_hash(path, source, qualname)
    assert h.startswith(scheme) and h == b.member_hash(path, again, qualname) == b.member_hash(path, "\ufeff" + source, qualname)
    assert [s.qualname for s in b.extract_file(path, source).symbols if s.qualname == qualname] == [qualname]
    assert b.classify(path, source, again, qualname).kind in (langs.UNCHANGED, langs.COMMENT_ONLY)
    assert b.classify(path, source, "", qualname).kind == langs.REMOVED and b.classify(path, "", source, qualname).kind == langs.ADDED
    assert b.classify(path, source, "([{", qualname) == langs.Change(langs.UNPARSEABLE, b.symbol_source(path, source, qualname), None)
    for nothing in (None, "", "([{"):  # a file that isn't there, is empty or doesn't parse
        assert b.member_hash(path, nothing, qualname) is None and b.symbol_source(path, nothing, qualname) is None
        assert b.decorator_hash(path, nothing, qualname) == ""
    assert not b.parses(path, None) and not b.parses(path, "([{") and b.parses(path, source)


@pytest.mark.unit
def test_a_kind_of_file_without_a_backend_is_read_as_python():
    """`astdiff` was made for Python alone, and callers still leave the path out."""
    src = "def f():\n    return 1\n"
    assert astdiff.member_hash(src, "f") == astdiff.member_hash(src, "f", path="bin/run") == PY.member_hash("a.py", src, "f")


@pytest.mark.unit
@pytest.mark.parametrize("stored", ["", "py2:", "py3:"])
def test_a_hash_that_is_empty_matches_nothing(stored):
    """Such a record is damaged, and a member that is gone has no hash either."""
    for src in ("LIMIT = 1\n", "", None):
        assert not PY_MATCHES(stored, src, "LIMIT") and not PY_MATCHES(stored, src, "LIMIT", first=True)


@pytest.mark.unit
def test_a_hash_of_another_kind_matches_nothing():
    src = "LIMIT = 1\n"
    h = PY.member_hash("a.py", src, "LIMIT").removeprefix("py3:")
    assert PY_MATCHES("py3:" + h, src, "LIMIT") and not any(PY_MATCHES(tag + h, src, "LIMIT") for tag in ("py4:", "ts1:", "json1:"))


@pytest.mark.unit
def test_what_an_empty_file_held_is_nothing():
    for path in ("a.py", "a.ts", "a.astro", "a.json"):
        b = langs.backend_for(path)
        broken = "---\nconst x = (\n---\n" if path == "a.astro" else "([{"
        assert b.classify(path, "", broken, "default") == langs.Change(langs.UNPARSEABLE, None, None), path


@pytest.mark.unit
def test_decorators_are_those_of_the_first_definition():
    """The hash in every stamp covers no others, and what the member's own hash says is asked besides."""
    one, two = "@cached\ndef f(): ...\n", "@slow\ndef f(): ...\n"
    h = PY.decorator_hash("a.py", one, "f")
    assert h and PY.decorator_hash("a.py", one + two, "f") == h != PY.decorator_hash("a.py", two + one, "f")
    assert PY.member_hash("a.py", one + two, "f") != PY.member_hash("a.py", one, "f")


@pytest.mark.unit
@pytest.mark.parametrize("path, alias", [
    ("web/Header.tsx", "Header"), ("web/components/index.ts", "components"), ("web/pages/index.astro", "index"), ("web/eslint.config.mjs", None),
])
def test_the_name_a_default_export_goes_by(path, alias):
    assert TS.default_alias(path) == alias


def _web(folder, files):
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    subprocess.run(["git", "-C", str(folder), "add", "-A"], check=True)
    return folder


def test_an_import_through_a_path_alias_leads_to_its_file(tmp_path):
    r = _web(tmp_path, {"tsconfig.json": '{"compilerOptions": {"paths": {"@ui/*": ["./web/ui/*"]}}}', "web/ui/Card.ts": "export function Card() {}\n",
                        "web/index.ts": 'export { Card as Tile } from "@ui/Card";\n'})
    idx = sy.index(r, "WORKTREE")
    assert [(s.path, s.qualname) for s in idx.by_qualname("Tile")] == [("web/ui/Card.ts", "Card")]


def test_how_long_a_module_is(tmp_path):
    """`path_anchors` compares it: 600 lines still bind whole."""
    r = _web(tmp_path, {"a.ts": "let x = 1;\n" * 3, "b.ts": "let x = 1;\nlet y = 1;"})
    assert sy.index(r, "WORKTREE").lines == {"a.ts": 4, "b.ts": 2}


def test_without_the_parser_a_web_project_is_told(tmp_path, monkeypatch, capsys):
    r = _web(tmp_path, {"web/a.ts": "export function f() {}\n", "b.py": "def g(): ...\n", "vault/N.md": "`f()` and `g()`\n", ".asbuilt/config.json": '{"vault": "vault"}'})
    assert install.check_languages(r) is None

    def missing(grammar):
        raise langs.Unavailable("not here")
    missing.cache_clear = lambda: None
    monkeypatch.setattr(typescript, "_language", missing)
    monkeypatch.setattr(typescript, "_PARSERS", typescript._Parsers())
    typescript._module.cache_clear()
    idx = sy.index(r, "WORKTREE")
    assert idx.unavailable == {"typescript"} and idx.files == {"b.py"}
    assert arrivals.quals("web/a.ts", "export function f() {}\n") == set()
    assert "tree-sitter parser could not load" in install.check_languages(r)
    coverage.coverage(r, "vault")
    assert capsys.readouterr().out.startswith("warning: typescript files present but not parseable here")


@pytest.mark.unit
def test_each_thread_has_its_own_parser():
    """A parser keeps the state of the parse it is in. The binding of today lets no other Python thread run
    meanwhile; one that does would mix two files up."""
    n = 8
    together, made, results = threading.Barrier(n), [None] * n, [None] * n
    source = lambda i, j: f"export class C{i} {{\n  m{j}(x: number) {{ return x + {i * j} }}\n}}\n" * 20

    def work(i):
        together.wait(10)
        made[i] = (typescript._parser("ts"), typescript._parser("tsx"))
        together.wait(10)
        results[i] = [TS.member_hash("a.ts", source(i, j), f"C{i}.m{j}") for j in range(20)]

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len({id(p) for pair in made for p in pair}) == 2 * n
    typescript._module.cache_clear()
    assert results == [[TS.member_hash("a.ts", source(i, j), f"C{i}.m{j}") for j in range(20)] for i in range(n)]
    with ThreadPoolExecutor(1) as one:  # and one thread has one, however many files it reads
        assert one.submit(lambda: typescript._parser("ts") is typescript._parser("ts")).result()


def test_no_parser_is_loaded_before_a_file_needs_it():
    """`--version` has no use for one, and neither has a project in Python."""
    code = """if True:
        import sys
        from asbuilt import cli
        loaded = lambda: {m for m in sys.modules if m.startswith(("tree_sitter", "asbuilt.langs", "asbuilt.symbols"))}
        try:
            cli.main(["--version"])
        except SystemExit:
            assert not loaded(), loaded()
        from asbuilt import langs
        assert langs.is_code("a.ts") and langs.backend_for("a.py").parses("a.py", "x = 1") and "tree_sitter" not in sys.modules
        assert langs.backend_for("a.ts").parses("a.ts", "let x = 1") and "tree_sitter" in sys.modules
        print("ok")"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.stdout.endswith("ok\n"), out.stderr
