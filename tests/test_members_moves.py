import pytest

from asbuilt import astdiff, audit as au, checker as ck, gitx, moves, stamps as st, symbols as sy
from asbuilt.langs import python
from asbuilt.workspace import RecordStore
from _helpers import V, _ack, _commit, _git, _note, _state, _sub, _verify

SRC = '''\
import x

@deco
def f(a, b=1):
    """doc"""
    # comment
    return a + b

class C(Base):
    level: int = 0

    def m(self, y: int) -> int:
        return y

    def other(self):
        return 1
'''


def mut(old, new):
    assert old in SRC
    return SRC.replace(old, new)


@pytest.mark.unit
def test_member_hash_ignores_comments_docstrings_formatting():
    h = astdiff.member_hash(SRC, "f")
    assert h == astdiff.member_hash(mut("# comment", "# changed"), "f")
    assert h == astdiff.member_hash(mut('"""doc"""', '"""other"""'), "f")
    assert h == astdiff.member_hash(mut("return a + b", "return  a+b"), "f")
    assert h != astdiff.member_hash(mut("return a + b", "return a - b"), "f")
    assert h != astdiff.member_hash(mut("@deco", "@other"), "f")
    assert h != astdiff.member_hash(mut("def f(a, b=1)", "async def f(a, b=1)"), "f")


@pytest.mark.unit
def test_class_shell_hash_ignores_method_bodies_but_not_members_or_fields():
    h = astdiff.member_hash(SRC, "C")
    assert h == astdiff.member_hash(mut("return y", "return y + 1"), "C")  # method body: not the class's concern
    assert h != astdiff.member_hash(mut("    def other(self):\n        return 1\n", ""), "C")  # member removed
    assert h != astdiff.member_hash(mut("level: int = 0", "level: int = 1"), "C")  # field changed
    assert h != astdiff.member_hash(mut("class C(Base)", "class C(Other)"), "C")
    m = astdiff.member_hash(SRC, "C.m")
    assert m != astdiff.member_hash(mut("return y", "return y + 1"), "C.m")
    assert m == astdiff.member_hash(mut("return 1", "return 2"), "C.m")  # sibling method: irrelevant
    assert astdiff.member_hash(SRC, "C.level") != astdiff.member_hash(mut("level: int = 0", "level: int = 1"), "C.level")
    assert astdiff.member_hash(SRC, "nope") is None and astdiff.member_hash("def (", "f") is None


@pytest.mark.unit
def test_member_hashes_are_tagged_and_python_version_stable():
    h = astdiff.member_hash(SRC, "f")
    assert h.startswith("py3:")
    assert "posonlyargs" not in python._stable_dump(__import__("ast").parse(SRC).body[1])  # no empty fields
    legacy = python._member_hash(SRC, "f", "0.1 on 3.13")  # a 0.1 stamp's bare hash
    assert astdiff.member_matches(legacy, SRC, "f") and astdiff.member_matches(h, SRC, "f")
    assert not astdiff.member_matches(h, mut("return a + b", "return a - b"), "f")
    assert astdiff.member_hash("export function f() {}", "f", path="x.ts").startswith("ts1:")


@pytest.mark.unit
def test_stamp_round_trip_keeps_hash_schemes():
    from asbuilt import stamps as st
    b = st.Binding(sig="abcd", members={"f": "py2:0011", "g": "ts1:2233", "h": "4455"})
    s = st.Stamp(note="n.md", note_hash="sha256:x", bindings={"a.py#f": b}, mentions={}, unresolved=[],
                 stamped="2026-10-23T00:00:00Z", by="t", verdict="initial")
    line = s.to_json()
    assert '["h","ast:4455"]' in line and '["f","py2:0011"]' in line  # legacy stays `ast:`-tagged on disk
    assert st.Stamp.from_json(line).bindings["a.py#f"].members == {"f": "py2:0011", "g": "ts1:2233", "h": "4455"}


# --- what a binding was made from, and where that code is now (`moves`)


BOX = "def deco(c):\n    return c\n\n\n@deco\nclass Box:\n    def area(self):\n        return 1\n\n    def side(self):\n        return 2\n"


def _source(r, note, target):
    records = RecordStore.at(r, V)
    return moves.stamped_source(moves.CodeView(records.ws), f"{V}/{note}", target, records.stamps.latest(note).bindings[target])


def _view(r):
    return moves.CodeView(RecordStore.at(r, V).ws)


@pytest.mark.parametrize("names", ["`Box`", "`Box.area()`"])
def test_a_commit_with_another_decorator_is_not_what_was_stamped(repo, names, capsys):
    """drift's fingerprint leaves decorators out, so the commit that brought it into drift.lock can have another one than the code that
    was looked at since."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, f"See {names}.")
    _commit(repo)
    first = _source(repo, "N.md", "src/pkg/box.py#Box")
    assert first == (gitx.run(repo, "rev-parse", "HEAD").strip(), BOX)
    _sub(repo, "src/pkg/box.py", "@deco\n", "@deco  # twice\n@deco\n")
    _ack(repo, "N.md")
    _commit(repo)
    assert _source(repo, "N.md", "src/pkg/box.py#Box") == (None, None)
    _sub(repo, "src/pkg/box.py", "@deco  # twice\n@deco\n", "")
    found = _state(repo, "N.md").findings
    assert found and all(f.base_commit is None and "@deco" not in (f.was or "") for f in found)  # it said "was: @deco"


def test_notes_about_the_same_code_search_the_history_once(repo, monkeypatch):
    (repo / "src/pkg/box.py").write_text(BOX)
    for i, names in enumerate(("`Box`", "`Box`", "`Box.area()`", "`Box.side()`", "`Box.area()` of `Box`")):
        _note(repo, f"See {names}.", f"N{i}.md")
    _commit(repo)
    _sub(repo, "src/pkg/box.py", "class Box:\n", "class Box:\n    size = 0\n\n")
    searched, real = [], gitx.diff_bases
    monkeypatch.setattr(gitx, "diff_bases", lambda repo, doc, *a: searched.append(doc) or real(repo, doc, *a))
    rs = {r.note: r for r in au.verify(repo, V)}
    assert len(searched) == 1 and searched[0].startswith(f"{V}/N")
    assert {f.base_commit for i in range(5) for f in rs[f"N{i}.md"].findings} == {gitx.run(repo, "rev-parse", "HEAD").strip()}
    assert [ck.mechanically_benign(rs[f"N{i}.md"]) for i in range(5)] == [False, False, True, True, False]


def test_what_one_note_finds_is_no_answer_for_another_text_or_note(repo, monkeypatch):
    """The same fingerprint with other decorators is another text; and that one note's history has nothing doesn't mean the next one's hasn't."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "See `Box`.")
    _commit(repo)
    code, target = _view(repo), "src/pkg/box.py#Box"
    b = st.load(repo / V).latest("N.md").bindings[target]
    other = st.Binding(b.sig, "ast:ffff", b.qualnames, b.members)
    assert moves.stamped_source(code, f"{V}/N.md", target, b)[1] == BOX
    assert moves.stamped_source(code, f"{V}/N.md", target, other) == (None, None)
    code, bases = _view(repo), {f"{V}/N.md": ["HEAD"]}
    monkeypatch.setattr(gitx, "diff_bases", lambda repo, doc, *a: iter(bases.get(doc, ())))
    assert moves.stamped_source(code, f"{V}/M.md", target, b) == (None, None)
    assert moves.stamped_source(code, f"{V}/N.md", target, b) == ("HEAD", BOX)
    assert moves.stamped_source(code, f"{V}/M.md", target, b) == ("HEAD", BOX)  # and by now it is known


LIMITS = "LIMIT = 5\n\n\ndef clamp(n):\n    return min(n, LIMIT)\n"


@pytest.fixture
def limits(repo):
    """A note about a file as a whole that names one constant in it, but not its path."""
    (repo / ".asbuilt/config.json").write_text(f'{{"vault": "{V}", "path_anchors": "file"}}\n')
    (repo / "src/limits.py").write_text(LIMITS)
    _note(repo, "`limits` keeps numbers in bounds, and `LIMIT` is the highest.")
    _commit(repo)
    b = st.load(repo / V).latest("N.md").bindings["src/limits.py"]
    assert set(b.qualnames) == {"", "LIMIT"} and list(b.members) == ["LIMIT"]
    return repo


def test_a_deleted_file_has_not_moved_because_one_constant_of_it_has(limits, capsys):
    (limits / "src/limits.py").unlink()
    (limits / "src/numbers.py").write_text("LIMIT = 5\n")
    _commit(limits, blocked=True)  # it was acked: "moved"
    assert "N.md" in capsys.readouterr().out
    _git(limits, "commit", "-qm", "past the gate", "--no-verify")
    r = _state(limits, "N.md")
    assert r.state == ck.BROKEN and ck.classify_report(r) is ck.ReportDisposition.ACTIONABLE and _verify() == 1


def test_a_file_that_is_all_there_under_another_name_has_moved(limits, capsys):
    _git(limits, "mv", "src/limits.py", "src/numbers.py")
    r = _state(limits, "N.md")
    assert [(f.kind, f.detail) for f in r.findings] == [("moved", "now in src/numbers.py")] and ck.mechanically_benign(r)
    _commit(limits)
    assert "auto-acked, because nothing they say changed: N.md" in capsys.readouterr().out and _verify() == 0


@pytest.mark.parametrize("edit, kind", [
    (("export default", "// Bounds.\nexport default"), "moved-from-named-file"), (("  return", "    return"), "moved-from-named-file"),
    (("const LIMIT = 5", "const LIMIT = 6"), "anchor-missing"),  # the function is as it was, and the file isn't
])
def test_a_module_that_moved_may_have_other_comments(repo, edit, kind):
    (repo / "src/clamp.ts").write_text("const LIMIT = 5;\n\nexport default function clamp(n: number) {\n  return Math.min(n, LIMIT);\n}\n")
    _note(repo, "See `src/clamp.ts`.")
    _commit(repo)
    _git(repo, "mv", "src/clamp.ts", "src/bounds.ts")
    _sub(repo, "src/bounds.ts", *edit)
    _git(repo, "add", "-A")
    assert kind in {f.kind for f in _state(repo, "N.md").findings}


def test_a_name_without_a_hash_has_not_moved_with_the_others(limits):
    """Nothing can tell whether it is there, unless all of the file is."""
    target, records = "src/limits.py", RecordStore.at(limits, V)
    b = records.stamps.latest("N.md").bindings[target]
    _git(limits, "mv", target, "src/numbers.py")
    (limits / "src/numbers.py").write_text("LIMIT = 5\n")
    where = lambda *names: moves.moves(moves.CodeView(records.ws), f"{V}/N.md", target, st.Binding(b.sig, "", [*names], b.members),
                                       lambda: sy.index_worktree(limits))
    assert where("LIMIT") == {"LIMIT": "src/numbers.py"}
    assert where("LIMIT", "clamp") == {"LIMIT": "src/numbers.py", "clamp": None} and where("LIMIT", "") == {"LIMIT": "src/numbers.py", "": None}
    (limits / "src/numbers.py").write_text(LIMITS)
    assert where("LIMIT", "clamp", "") == dict.fromkeys(("LIMIT", "clamp", ""), "src/numbers.py")
