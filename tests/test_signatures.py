"""`asbuilt signatures`: exported API changes between two versions, and staged / per-commit over git."""

import json
import subprocess

import pytest

from asbuilt import cli, signatures as sg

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
