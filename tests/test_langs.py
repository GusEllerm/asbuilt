"""The language backends: which one reads a file, what each can do, and what they share (`asbuilt.langs`)."""

import ast
import graphlib
import importlib.util
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from asbuilt import arrivals, astdiff, coverage, install, langs, symbols as sy
from asbuilt.langs import base, configkeys, python, typescript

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
    """A parser keeps the state of the parse it is in. While tree-sitter 0.27 reads 16,384 bytes or more, other threads run,
    and one that wanted the same parser would get an error. What was read is shared: several threads ask one tree at once."""
    n = 8
    together = threading.Barrier(n, timeout=30)
    source = lambda i, members: f"export class C{i} {{\n" + "".join(f"  m{j}(x: number) {{ return x + {i * j} }}\n" for j in range(members)) + "}\n"
    small, large = [source(i, 20) for i in range(n)], [source(i, 600) for i in range(n)]
    assert all(len(s) < 16_384 for s in small) and all(len(s) >= 16_384 for s in large)
    hashes = lambda text, i: [TS.member_hash("a.ts", text, f"C{i}.m{j}") for j in (0, 7, 19)]

    with ThreadPoolExecutor(n) as pool:
        def at_once(work):
            """`work(0)` to `work(7)`, each in a thread of its own: none starts before all have one. An error in one is raised here."""
            return list(pool.map(lambda i: (together.wait(), work(i))[1], range(n)))
        made = at_once(lambda i: [typescript._parser(g) for g in ("ts", "tsx", "ts")])
        assert all(a is again for a, _, again in made) and len({id(p) for a, b, _ in made for p in (a, b)}) == 2 * n
        typescript._module.cache_clear()
        apart = at_once(lambda i: [hashes(small[i], i), hashes(large[i], i)])
        typescript._module.cache_clear()
        first = at_once(lambda i: hashes(large[0], 0))  # all want to read one file
        again = at_once(lambda i: hashes(large[0], 0))  # which has been read by now
        assert typescript._module.cache_info().hits >= 3 * n
    typescript._module.cache_clear()
    assert apart == [[hashes(small[i], i), hashes(large[i], i)] for i in range(n)]
    assert first == again == [hashes(large[0], 0)] * n and None not in first[0]


def _imports(package):
    """Which modules of a package import which, wherever the import is written: at the top, in a function or for types only."""
    files = {f"{package.__name__}.{f.stem}".removesuffix(".__init__"): f for f in Path(package.__file__).parent.glob("*.py")}
    found = {}
    for name, f in files.items():
        out = set()
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                out |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                start = importlib.util.resolve_name("." * node.level + (node.module or ""), package.__name__) if node.level else node.module
                out |= {start, *(f"{start}.{a.name}" for a in node.names)}
        found[name] = out & files.keys()
    return found


@pytest.mark.unit
def test_the_modules_of_langs_do_not_import_each_other_in_a_circle():
    """The backends need what is in `base`, never the package that looks them up."""
    found = _imports(langs)
    list(graphlib.TopologicalSorter(found).static_order())  # raises CycleError
    assert found["asbuilt.langs.base"] == set() and found["asbuilt.langs"] == found.keys() - {"asbuilt.langs"}


@pytest.mark.unit
def test_what_every_module_may_use_is_offered_by_langs():
    assert set(langs.__all__) == {n for n in vars(langs) if not n.startswith("_") and n not in ("annotations", "functools", "LOOKUP")
                                  and not isinstance(getattr(langs, n), type(langs))} and langs.Symbol is base.Symbol


@pytest.mark.unit
@pytest.mark.parametrize("path, extension", [
    ("a.py", ".py"), ("web/x.test.tsx", ".tsx"), ("Makefile", ""), ("bin/run", ""), ("", ""), (".gitignore", ".gitignore"), ("a.", "."),
])
def test_the_extension_of_a_path(path, extension):
    assert langs._extension(path) == extension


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
