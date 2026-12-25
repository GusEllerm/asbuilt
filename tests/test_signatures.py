"""`asbuilt signatures`: exported API changes between two versions, and staged / per-commit over git."""

import json
import subprocess

import pytest

from asbuilt import cli, langs, signatures as sg

TS = '''\
// Store API.
export function fileCard(id: string, opts = { draft: false }): Card { return make(id) }
export const listCards = async (tag?: string): Promise<Card[]> => all(tag)
function helper() { return 1 }
function internal() { return 2 }
export interface Card { id: string; title: string }
export type Id = string
export class Store extends Base {
  version: number = 1
  #hidden = 2
  private cache = new Map()
  save(card: Card): void { this.cache.set(card.id, card) }
}
export { helper as util }
export default function main() {}
'''

PY = '''\
__all__ = ["Card", "file_card"]
class Card:
    id: str
    title: str = ""
    def render(self, width: int = 80) -> str: return self.title
    def _private(self): pass
def file_card(card_id: str, draft: bool = False) -> "Card": return Card()
def internal(): pass
'''


def kinds(path, old, new):
    return {(c.qualname, c.kind) for c in sg.compare(path, old, new)}


@pytest.mark.unit
def test_ts_exported_surface():
    names = set(sg.api("src/api.ts", TS))
    assert names == {"fileCard", "listCards", "Card", "Id", "Store", "Store.version", "Store.save", "util", "main"}
    # not exported: internal, helper under its own name; not API: #hidden, private cache


@pytest.mark.unit
def test_ts_what_counts():
    p = "src/api.ts"
    edit = lambda a, b: TS.replace(a, b)
    assert kinds(p, TS, edit("opts = { draft: false }", "opts = { draft: true }")) == {("fileCard", "signature")}
    assert kinds(p, TS, edit("save(card: Card): void", "save(card: Card, force = false): void")) == {("Store.save", "signature")}
    assert kinds(p, TS, edit("title: string }", "title: string; tags: string[] }")) == {("Card", "signature")}
    assert kinds(p, TS, edit("async (tag?: string)", "(tag?: string)")) == {("listCards", "signature")}
    assert kinds(p, TS, edit("extends Base", "extends Other")) == {("Store", "signature")}
    assert kinds(p, TS, edit("version: number = 1", "version: string = '1'")) == {("Store.version", "signature")}
    for a, b in [("return make(id)", "return make2(id)"),  # body
                 ("// Store API.", "// The Store API."),  # comment
                 ("version: number = 1", "version: number = 2"),  # a field's initial value
                 ("private cache = new Map()", "private cache = new Map<string, Card>()"),  # private
                 ("function internal() { return 2 }", "function internal(x: number) { return x }")]:  # not exported
        assert kinds(p, TS, edit(a, b)) == set(), a
    assert kinds(p, TS, edit("export type Id = string\n", "")) == {("Id", "removed")}
    assert kinds(p, TS, TS + "export const VERSION = '1'\n") == {("VERSION", "added")}


@pytest.mark.unit
def test_python_what_counts():
    p = "pkg/models.py"
    edit = lambda a, b: PY.replace(a, b)
    assert set(sg.api(p, PY)) == {"Card", "Card.id", "Card.title", "Card.render", "file_card"}  # __all__ decides
    assert kinds(p, PY, edit("width: int = 80", "width: int = 100")) == {("Card.render", "signature")}
    assert kinds(p, PY, edit('title: str = ""', 'title: str = "x"')) == {("Card.title", "signature")}  # a dataclass default
    assert kinds(p, PY, edit("draft: bool = False) ->", "draft: bool = False, *, tags=()) ->")) == {("file_card", "signature")}
    assert kinds(p, PY, edit("return Card()", "return Card()  # new")) == set()
    assert kinds(p, PY, edit("def internal(): pass", "def internal(x): pass")) == set()
    c = next(iter(sg.compare(p, PY, edit("width: int = 80", "width: int = 100"))))
    assert c.was == "def render(self, width: int=80) -> str" and c.now == "def render(self, width: int=100) -> str"


@pytest.mark.unit
def test_python_names_with_underscores_and_constants():
    p = "pkg/store.py"
    src = """__version__ = "1"
LIMIT = 3
TIMEOUT: int = 5
_seen = {}
class Store:
    SIZE = 3
    __slots__ = ("path",)
    _open = False
    def __init__(self, path: str): self.path = path
    def __eq__(self, other): return self.path == other.path
    def __load(self): ...
    def _close(self): ...
"""
    edit = lambda a, b: src.replace(a, b)
    assert set(sg.api(p, src)) == {"LIMIT", "TIMEOUT", "Store", "Store.SIZE", "Store.__slots__", "Store.__init__", "Store.__eq__"}
    assert kinds(p, src, edit("path: str)", "path: str, mode='r')")) == {("Store.__init__", "signature")}  # how a Store is made
    assert kinds(p, src, edit("SIZE = 3", "SIZE = 4")) == {("Store.SIZE", "signature")}
    assert kinds(p, src, edit("TIMEOUT: int", "TIMEOUT: float")) == {("TIMEOUT", "signature")}
    assert kinds(p, src, edit("TIMEOUT: int = 5", "TIMEOUT: int = 6")) == kinds(p, src, edit("LIMIT = 3", "LIMIT = 4")) == set()  # a value
    assert kinds(p, src, edit("LIMIT = 3\n", "")) == {("LIMIT", "removed")}
    assert kinds(p, src, edit('"1"', '"2"')) == kinds(p, src, edit("_close(self)", "_close(self, now)")) == set()


@pytest.mark.unit
def test_ts_enums():
    """Whole: what is in one is part of its own signature, and gets no line of its own."""
    p = "src/api.ts"
    src = """export enum Color { Red = 1, Green }
export const enum Size { S, M }
enum Hidden { A }
"""
    edit = lambda a, b: src.replace(a, b)
    api = sg.api(p, src)
    assert set(api) == {"Color", "Size"} and api["Color"].text == "enum Color { Red = 1, Green }"
    assert kinds(p, src, edit("Green }", "Green, Blue }")) == kinds(p, src, edit("Red = 1", "Red = 2")) == {("Color", "signature")}
    assert kinds(p, src, edit("const enum", "enum")) == {("Size", "signature")}
    assert kinds(p, src, edit("Green }", "Green /* leaf */ }")) == set()
    assert kinds(p, src, edit("{ A }", "{ A, B }")) == set()  # not exported


GEO = """export namespace Geo {
  const cache = new Map<number, number>();
  function square(r: number) { return r * r }
  export const R: number = 6371;
  export function area(r: number, unit = "km"): number { return square(r) * Math.PI }
  export const scale = (f: number): number => f * R;
  export interface Point { x: number; y: number }
  export type Id = string;
  export enum Axis { X, Y }
  export class Shape { private n = 1; draw(on: Canvas): void { on.fill(this.n) } }
  export namespace Units { export function km(m: number) { return m / 1000 } namespace Old { export const mile = 1609 } }
}
"""


@pytest.mark.unit
def test_what_a_namespace_exports_has_a_signature_of_its_own():
    """The namespace was one signature with all that is in it, so each change in the body of a function, or to a name that it keeps for
    itself, was listed as a change of the exported API."""
    p = "src/geo.ts"
    api = sg.api(p, GEO)
    assert set(api) == {"Geo", *(f"Geo.{n}" for n in ("R", "area", "scale", "Point", "Id", "Axis", "Shape", "Shape.draw", "Units", "Units.km"))}
    assert (api["Geo"].text, api["Geo.area"].text) == ("namespace Geo", 'function area(r: number, unit = "km"): number')

    def after(*edits):
        now = GEO
        for a, b in edits:
            assert now.count(a) == 1, a
            now = now.replace(a, b)
        return kinds(p, GEO, now)
    for a, b in (("square(r) * Math.PI", "Math.PI * square(r)"), ("f * R;", "f * 2;"), ("on.fill(this.n)", "on.clear()"), ("m / 1000", "m * 0.001"),
                 ("6371", "6378"), ("square(r: number) { return r * r }", "square(r: number, by = r) { return r * by }"),  # it isn't exported
                 ("  const cache = new Map<number, number>();\n", ""), ("mile = 1609", "mile: number = 1610"), ("export type Id", "/** Its name. */ export type Id")):
        assert after((a, b)) == set(), a
    for a, b, name in ((', unit = "km")', ")", "area"), ("): number { return square", "): string { return square", "area"), ("(f: number)", "(f: string)", "scale"),
                       ("y: number }", "y: number; z: number }", "Point"), ("Id = string", "Id = number", "Id"), ("X, Y }", "X, Y, Z }", "Axis"),
                       ("R: number", "R: bigint", "R"), ("on: Canvas", "on: Svg", "Shape.draw"), ("class Shape", "class Shape extends Base", "Shape"),
                       ("km(m: number)", "km(m: number, digits = 2)", "Units.km")):
        assert after((a, b)) == {(f"Geo.{name}", "signature")}, a
    assert after(("  export type Id = string;\n", "")) == {("Geo.Id", "removed")} and after(("export enum", "enum")) == {("Geo.Axis", "removed")}
    assert after(("function square", "export function square")) == {("Geo.square", "added")}
    assert after(("function km", "function miles")) == {("Geo.Units.km", "removed"), ("Geo.Units.miles", "added")}
    assert after(("namespace Old", "export namespace Old")) == {("Geo.Units.Old", "added"), ("Geo.Units.Old.mile", "added")}
    assert after(("export namespace Geo", "namespace Geo")) == {(n, "removed") for n in api}


@pytest.mark.unit
@pytest.mark.parametrize("src, names", [
    ("export namespace A.B.C { export function f() {} function g() {} }", "A A.B A.B.C A.B.C.f"),
    ("export namespace A { export const x = 1 }\nexport namespace A { export const y = 2; const x = 3 }", "A A.x A.y"),
    ("namespace N { export const x = 1 }\nexport { N as M }", "M M.x"), ("namespace N { export const x = 1 }\nexport default N", "N N.x"),
    ("namespace N { export const x = 1 }", ""), ("export namespace N { function f() {} function g() {} export { f as h } }", "N N.h"),
    ("export class C { p(): void {} }\nexport namespace C { export type T = 1; const q = 1 }", "C C.p C.T"),
    ("export enum E { A }\nexport namespace E { export function parse(s: string) { return s } }", "E E.parse"),
    ("export function f() {}\nexport namespace f { export const v = 1; const w = 2 }", "f f.v"),
    ("export module M { export const x = 1 }", "M M.x"), ("export namespace Empty {}", "Empty"),
    # Where nothing runs, all is exported without the word, unless a list says what is.
    ("export declare namespace D { function f(): void; namespace I { const z: 1 } }", "D D.f D.I D.I.z"),
    ("export declare namespace D { function f(): void; const c: 1; export { f } }", "D D.f"),
    ("declare namespace D { const c: 1 }", ""), ('declare module "x" { export const y: 1 }\ndeclare global { namespace G { const z: 1 } }', ""),
])
def test_ts_namespaces_in_every_form(src, names):
    assert set(sg.api("src/a.ts", src)) == set(names.split())


@pytest.mark.unit
def test_a_namespace_in_a_declaration_file_exports_all_of_it():
    src = "export namespace D { function f(a: number): void; export const c: number }"
    for path, names in (("src/a.d.ts", {"D", "D.f", "D.c"}), ("src/a.d.mts", {"D", "D.f", "D.c"}), ("src/a.ts", {"D", "D.c"}), ("src/a.dts.ts", {"D", "D.c"})):
        assert set(sg.api(path, src)) == names, path
    assert kinds("src/a.d.ts", src, src.replace("a: number", "a: string")) == {("D.f", "signature")}
    assert kinds("src/a.d.ts", src, src.replace("function f", "export function f")) == set()  # it was exported


@pytest.mark.unit
def test_what_two_declarations_say_of_one_name_counts_together():
    p = "src/a.ts"
    src = ("export namespace A { export interface I { a: 1 } }\nexport namespace A { export interface I { b: 2 } }\n"
           "export class C { parse(): void {} }\nexport namespace C { export function parse(s: string) { return 1 } }\n")
    for a, b, name in (("a: 1", "a: 2", "A.I"), ("b: 2", "b: 3", "A.I"), ("parse():", "parse(x: 1):", "C.parse"), ("(s: string)", "(s: number)", "C.parse")):
        assert kinds(p, src, src.replace(a, b)) == {(name, "signature")}, a
    assert kinds(p, src, src.replace("return 1", "return 2")) == set()
    assert kinds(p, src, src + "export namespace A { export const more = 1 }\n") == {("A.more", "added")}  # another block of A is no change of A


@pytest.mark.unit
def test_an_export_that_has_no_entry_counts_for_its_namespace():
    """Nothing that was listed is left out now, though these have no name of their own to be listed under."""
    p, src = "src/a.ts", "export namespace A { export import S = Other.S; export const { a, b: c } = make(1), d = 2 }"
    assert set(sg.api(p, src)) == {"A", "A.d"} and sg.api(p, src)["A"].text == "namespace A import S = Other.S; { a, b: c }"
    assert kinds(p, src, src.replace("Other.S", "Other.T")) == kinds(p, src, src.replace("b: c", "b")) == {("A", "signature")}
    assert kinds(p, src, src.replace("make(1)", "make(2)")) == set()


@pytest.mark.unit
def test_what_notes_bind_in_a_namespace_does_not_go_by_what_it_exports():
    p = "src/geo.ts"
    b = langs.backend_for(p)
    named = lambda: [s.qualname for s in b.extract_file(p, GEO).symbols]
    before = named(), b.member_hash(p, GEO, "Geo"), b.member_hash(p, GEO, "Geo.square")
    assert {"Geo", "Geo.square", "Geo.area"} <= {*before[0]} and all(before[1:]) and "Geo.Units.km" not in before[0]
    sg.api(p, GEO)
    assert (named(), b.member_hash(p, GEO, "Geo"), b.member_hash(p, GEO, "Geo.square")) == before


@pytest.mark.unit
def test_what_an_astro_component_takes_is_its_signature():
    p = "src/Card.astro"
    src = """---
interface Props { title: string; tone?: string }
const { title } = Astro.props;
const size = 3;
export const prerender = true;
---
<article>{title}</article>
"""
    edit = lambda a, b: src.replace(a, b)
    assert set(sg.api(p, src)) == {"default", "prerender"} and "title: string" in sg.api(p, src)["default"].text
    assert kinds(p, src, edit("title: string;", "title: string; href: string;")) == {("default", "signature")}
    assert kinds(p, src, edit("tone?: string", "tone: string")) == {("default", "signature")}
    assert kinds(p, src, edit("<article>", "<article class='x'>")) == kinds(p, src, edit("size = 3", "size = 4")) == set()
    assert kinds(p, src, edit("export const prerender = true;\n", "")) == {("prerender", "removed")}


@pytest.mark.unit
@pytest.mark.parametrize("path, src", [("src/api.ts", TS), ("pkg/models.py", PY)])
def test_a_file_with_a_byte_order_mark_has_the_same_api(path, src):
    """Editors on Windows write one. In Python it hid the whole file."""
    assert sg.api(path, "\ufeff" + src) == sg.api(path, src) != {}


@pytest.mark.unit
@pytest.mark.parametrize("path, src", [
    ("a.py", "def f(:"), ("a.ts", "export function f( {"), ("a.json", '{"a": 1}'), ("a.md", "# A"), ("a.py", None),
], ids=["python", "typescript", "config", "text", "no file"])
def test_a_file_that_has_no_api_to_read(path, src):
    assert sg.api(path, src) == {}


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout


def test_staged_and_per_commit_over_git(tmp_path, capsys, monkeypatch):
    repo = tmp_path
    _git(repo, "init", "-q", "-b", "main"); _git(repo, "config", "user.email", "t@t"); _git(repo, "config", "user.name", "t")
    (repo / "src").mkdir(); (repo / "tests").mkdir()
    (repo / "src/api.ts").write_text(TS)
    (repo / "tests/api.test.ts").write_text("export function fixture() {}\n")  # a test file is not API
    _git(repo, "add", "-A")
    assert {c.qualname for c in sg.changes(repo)} >= {"fileCard", "Card"}  # before the first commit: all added
    assert "fixture" not in {c.qualname for c in sg.changes(repo)}
    _git(repo, "commit", "-qm", "init")
    assert sg.changes(repo) == []
    (repo / "src/api.ts").write_text(TS.replace("opts = { draft: false }", "opts = { draft: true }"))
    _git(repo, "add", "-A")
    monkeypatch.chdir(repo)
    assert cli.main(["signatures", "--cached", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == [{"path": "src/api.ts", "qualname": "fileCard", "kind": "signature",
                    "was": "function fileCard(id: string, opts = { draft: false }): Card",
                    "now": "function fileCard(id: string, opts = { draft: true }): Card"}]
    _git(repo, "commit", "-qm", "draft default")
    assert [c.qualname for c in sg.changes(repo, rev="HEAD")] == ["fileCard"]
    assert all(c.kind == "added" for c in sg.changes(repo, rev="HEAD~1"))  # a root commit: against the empty tree
    assert cli.main(["signatures", "--rev", "no-such-rev"]) == 2  # errors are the only nonzero exit


@pytest.mark.unit
@pytest.mark.parametrize("error", [RecursionError, MemoryError])
def test_what_python_gives_up_on_is_not_a_file_without_an_api(monkeypatch, error):
    """Which of the two it is, and how deep is too deep, differs between versions."""
    def give_up(*_):
        raise error
    with monkeypatch.context() as mp:
        mp.setattr("asbuilt.langs.python.ast.parse", give_up)
        with pytest.raises(error):
            sg.api("a.py", "def f(): ...")


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q", "-b", "main"); _git(tmp_path, "config", "user.email", "t@t"); _git(tmp_path, "config", "user.name", "t")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize("before", [False, True], ids=["now", "already"])
def test_a_file_that_is_nested_too_deeply_is_an_error(git_repo, before, capsys):
    """To list nothing would say that its API is as it was."""
    deep = "TABLE = " + "-" * 60_000 + "1\n"  # every Python gives up on it
    (git_repo / "api.py").write_text("def pay(a): return a\n" + (deep if before else ""))
    _git(git_repo, "add", "-A"); _git(git_repo, "commit", "-qm", "x")
    (git_repo / "api.py").write_text("def pay(a, b): return a\n" + deep)
    _git(git_repo, "add", "-A")
    assert cli.main(["signatures", "--json"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and said.err.startswith("asbuilt signatures: ")


@pytest.mark.parametrize("cfg, listed", [
    ({}, {"src/a.py", "lib/b.ts"}), ({"code_roots": ["src"]}, {"src/a.py"}), ({"code_roots": ["lib/"]}, {"lib/b.ts"}),
    ({"ignore_paths": ["lib/**"]}, {"src/a.py"}),
])
def test_only_what_the_settings_call_code_is_listed(git_repo, cfg, listed):
    (git_repo / ".asbuilt").mkdir()
    (git_repo / ".asbuilt/config.json").write_text(json.dumps(cfg))
    for path, src in {"src/a.py": "def f(): ...\n", "lib/b.ts": "export function g() {}\n", "scripts/c.py": "def h(): ...\n"}.items():
        (git_repo / path).parent.mkdir()
        (git_repo / path).write_text(src)
    _git(git_repo, "add", "-A")
    assert {c.path for c in sg.changes(git_repo)} == listed
