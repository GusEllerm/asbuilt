import pytest

from asbuilt import astdiff, audit as au, checker as ck, cli, drift_io, gitx, moves, stamp as stp, stamps as st, symbols as sy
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
    monkeypatch.setattr(gitx, "diff_bases", lambda repo, doc, *a, **kw: searched.append(doc) or real(repo, doc, *a, **kw))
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
    monkeypatch.setattr(gitx, "diff_bases", lambda repo, doc, *a, **kw: iter(bases.get(doc, ())))
    assert moves.stamped_source(code, f"{V}/M.md", target, b) == (None, None)
    assert moves.stamped_source(code, f"{V}/N.md", target, b) == ("HEAD", BOX)
    # From here on it is known, for hashes that say all there is to know about the text. These don't:
    old = {"py2:": {q: h.replace("py3:", "py2:") for q, h in b.members.items()}, "0.1": {q: h.removeprefix("py3:") for q, h in b.members.items()}, "none": {}}
    for says_less in [st.Binding(b.sig, b.deco, b.qualnames, members) for members in old.values()] + [st.Binding(b.sig, b.deco, [*b.qualnames, ""], b.members)]:
        assert moves.stamped_source(code, f"{V}/M.md", target, says_less) == (None, None)
    assert moves.stamped_source(code, f"{V}/M.md", target, b) == ("HEAD", BOX)


@pytest.mark.parametrize("first", ["First.md", "Zero.md"])  # one that is looked at before the other, and one after it
def test_one_of_two_copies_that_is_removed_has_not_moved(repo, first, capsys):
    """What a note was stamped as may be shared; when it was stamped may not. The later one knew both copies."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "See `src/pkg/box.py#Box.area`.", first)
    _commit(repo)
    (repo / "src/pkg/copy.py").write_text(BOX)
    _commit(repo)
    _note(repo, "Of two boxes, `src/pkg/box.py#Box.area` is the first.", "Later.md")
    _commit(repo)
    (repo / "src/pkg/box.py").unlink()
    _git(repo, "commit", "-qam", "past the gate", "--no-verify")
    together = {r.note: r.state for r in au.verify(repo, V)}
    assert together["Later.md"] == _state(repo, "Later.md").state == ck.BROKEN and _verify() == 1
    capsys.readouterr()
    assert cli.main(["ack"]) == 1 and "BROKEN   Later.md" in capsys.readouterr().out


@pytest.mark.parametrize("shallow", [False, True])
def test_a_copy_counts_when_nothing_says_when_the_note_was_stamped(repo, tmp_path, shallow, monkeypatch):
    """After an ack of a decorator, which drift.lock doesn't show, or in a shallow clone."""
    for f in ("box.py", "copy.py"):
        (repo / "src/pkg" / f).write_text(BOX)
    _note(repo, "`src/pkg/box.py#Box.area` has a copy.")
    _commit(repo)
    _sub(repo, "src/pkg/box.py", "@deco\n", "@deco\n@deco\n")
    _commit(repo)
    assert st.load(repo / V).latest("N.md").by == "pre-commit"  # acked, because `area` is as it was
    (repo / "src/pkg/box.py").unlink()
    _git(repo, "commit", "-qam", "past the gate", "--no-verify")
    if shallow:
        _git(tmp_path, "clone", "-q", "--depth", "1", f"file://{repo}", "clone")
        repo = tmp_path / "clone"
        monkeypatch.chdir(repo)
    assert _state(repo, "N.md").state == ck.BROKEN and _verify() == 1


NAME = 'Box [v1.0] (ä+b) "x".md'  # git looks for it with a pattern


def _say_again(repo, how, *files):
    """The note is right about the code as it is now, and drift.lock doesn't show when that was said."""
    if how == "decorator":
        for f in files:
            _sub(repo, f"src/pkg/{f}.py", "@deco\n", "@deco\n@deco\n")
    elif how == "edit":
        _sub(repo, f"{V}/{NAME}", "counts", "still counts")
    else:
        _ack(repo, NAME)
    lock = (repo / "drift.lock").read_text()
    _commit(repo)
    assert (repo / "drift.lock").read_text() == lock and st.load(repo / V).latest(NAME).verdict == (st.UPDATE if how == "edit" else st.ACK)


@pytest.mark.parametrize("how", ["decorator", "edit", "ack"])
def test_a_copy_that_was_there_when_the_note_was_last_stamped(repo, how, capsys):
    """By the commit that bound the note, the code had moved to the copy: that was made since."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "`Box.area()` counts.", NAME)
    _commit(repo)
    (repo / "src/pkg/copy.py").write_text(BOX)
    _commit(repo)
    _say_again(repo, how, "box", "copy")
    (repo / "src/pkg/box.py").unlink()
    _git(repo, "commit", "-qam", "past the gate", "--no-verify")
    r = _state(repo, NAME)
    assert r.state == ck.BROKEN and [f.kind for f in r.findings] == ["anchor-missing"] and _verify() == 1
    capsys.readouterr()
    assert cli.main(["ack"]) == 1 and f"BROKEN   {NAME}" in capsys.readouterr().out


@pytest.mark.parametrize("amend", [False, True])
def test_a_copy_and_a_commit_that_stamps_the_note_and_removes_the_original(repo, amend):
    """In that commit the code is gone already, so the one before it says what there was when the note was stamped."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "`Box.area()` counts.", NAME)
    _commit(repo)
    (repo / "src/pkg/copy.py").write_text(BOX)
    _commit(repo)
    if amend:
        _say_again(repo, "edit")
    else:
        _ack(repo, NAME)
    (repo / "src/pkg/box.py").unlink()
    _git(repo, "commit", "-qam", "past the gate", "--no-verify", *["--amend"] * amend)
    assert _state(repo, NAME).state == ck.BROKEN and _verify() == 1


@pytest.mark.parametrize("unread", ["box", "copy"])
def test_a_copy_and_a_file_that_could_not_be_read(repo, unread, capsys):
    """It may have had the code, so nothing says that this arrived in the one when it left the other."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "`box.Box.area()` counts.")
    _commit(repo)
    (repo / "src/pkg/copy.py").write_text(BOX)
    _sub(repo, f"src/pkg/{unread}.py", BOX, BOX + "\n\ndef f(:\n    pass\n")
    _commit(repo)
    (repo / "src/pkg/box.py").unlink()
    (repo / "src/pkg/copy.py").write_text(BOX)
    capsys.readouterr()
    _commit(repo, blocked=True)
    assert '"N" is BROKEN' in capsys.readouterr().out


def test_code_that_drift_does_not_find_in_a_file_that_cannot_be_read(repo, capsys):
    """It is there, and it changed. That another file has it as it was doesn't mean that it moved."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "`Box.area()` counts.")
    _commit(repo)
    (repo / "src/pkg/box.py").write_text("X = [1, 2\n\n" + BOX.replace("return", "return 1 +"))
    (repo / "src/pkg/copy.py").write_text(BOX)
    capsys.readouterr()
    _commit(repo, blocked=True)
    assert '"N" is BROKEN' in capsys.readouterr().out
    _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    assert _verify() == 1 and cli.main(["ack"]) == 1


@pytest.mark.parametrize("how, state", [("edit", ck.CHANGED), ("ack", ck.CHANGED), ("decorator", ck.BROKEN)])
def test_code_that_moved_after_the_note_was_stamped_again(repo, how, state):
    """After an ack of a decorator nothing says when the note was bound to the code as it is, so the last commit decides, and that has it
    where it moved to."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "`Box.area()` counts.", NAME)
    _commit(repo)
    _say_again(repo, how, "box")
    _git(repo, "mv", "src/pkg/box.py", "src/pkg/moved.py")
    _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    r = _state(repo, NAME)
    assert r.state == state and ck.mechanically_benign(r) == (state == ck.CHANGED) and _verify() == (state == ck.BROKEN)


def test_a_copy_that_was_gone_when_the_note_was_last_stamped(repo):
    """An earlier stamp saw it. The last one says that there was only the original, so that did move."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "`Box.area()` counts.", NAME)
    _commit(repo)
    (repo / "src/pkg/moved.py").write_text(BOX)
    _commit(repo)
    _say_again(repo, "edit")
    (repo / "src/pkg/moved.py").unlink()
    _commit(repo)
    _say_again(repo, "ack")
    _git(repo, "mv", "src/pkg/box.py", "src/pkg/moved.py")
    _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    assert ck.mechanically_benign(_state(repo, NAME)) and _verify() == 0


@pytest.mark.parametrize("since", ["renamed", "dropped by a conflict", "not committed"])
def test_when_another_note_was_bound_says_nothing(repo, since):
    """The first one was, before there was a copy, and it is bound to the same code."""
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "See `src/pkg/box.py#Box.area`.", "First.md")
    _commit(repo)
    (repo / "src/pkg/copy.py").write_text(BOX)
    _commit(repo)
    note = "Later.md"
    _note(repo, "Of two boxes, `box.py` has the first, with `Box.area()`.", note)
    if since == "not committed":
        stp.stamp(repo, V, note, by="t")
    else:
        _commit(repo)
    assert set(st.load(repo / V).latest(note).bindings) == {"src/pkg/box.py#Box"}
    if since == "renamed":
        _git(repo, "mv", f"{V}/{note}", f"{V}/Last.md")
        note = "Last.md"
        _commit(repo)
    elif since == "dropped by a conflict":
        blocks = (repo / "drift.lock").read_text().split("[[bindings]]")
        (repo / "drift.lock").write_text("[[bindings]]".join(b for b in blocks if note not in b))
        _git(repo, "commit", "-qam", "x", "--amend", "--no-verify")
        assert not list(gitx.diff_bases(repo, f"{V}/{note}", "src/pkg/box.py#Box", drift_io.lock(repo)[f"{V}/First.md", "src/pkg/box.py#Box"], own_only=True))
    (repo / "src/pkg/box.py").unlink()
    _git(repo, "commit", "-qm", "past the gate", "--no-verify", "src/pkg/box.py")
    r = _state(repo, note)
    assert r.state == ck.BROKEN and [f.kind for f in r.findings] == ["anchor-missing"] and _verify() == 1


@pytest.mark.parametrize("scheme", ["py2:", ""])
@pytest.mark.parametrize("one, two", [("A1.md", "Z1.md"), ("Z1.md", "A1.md")])  # whichever is looked at first
def test_an_old_hash_is_compared_with_the_text_of_its_own_note(repo, capsys, one, two, scheme):
    """One from before 0.5 covers the first definition of a name, so a note that was stamped after a second one came has the same."""
    def older(note):
        _git(repo, "add", "-A")
        _note(repo, "Uses `twice()`.", note)
        stp.stamp(repo, V, note, by="t")
        s = st.load(repo / V).latest(note)
        for b in s.bindings.values():
            b.members = {"twice": f"{scheme}{python._member_hash(first, 'twice')}"}
        st.put(repo / V, s)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", note, "--no-verify")
    (repo / "src/pkg/two.py").write_text(first := "def twice():\n    return 1\n")
    older(one)
    _sub(repo, "src/pkg/two.py", "return 1\n", "return 1\n\n\ndef twice():\n    return 2\n")
    older(two)
    said = {r.note: r.state for r in au.verify(repo, V)}
    assert (said[one], said[two]) == (ck.CHANGED, ck.FRESH) and _verify() == 1
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0
    said = {r.note: r.state for r in au.verify(repo, V)}  # and that wasn't taken for read
    assert (said[one], said[two]) == (ck.CHANGED, ck.FRESH), capsys.readouterr().out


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
    """drift knows no symbols in a `.mjs`, so the function is bound with the file."""
    (repo / "src/clamp.mjs").write_text("const LIMIT = 5;\n\nexport default function clamp(n) {\n  return Math.min(n, LIMIT);\n}\n")
    _note(repo, "See `clamp()` in `src/clamp.mjs`.")
    _commit(repo)
    b = st.load(repo / V).latest("N.md").bindings
    assert {t: (set(x.qualnames), [*x.members]) for t, x in b.items()} == {"src/clamp.mjs": ({"", "clamp"}, ["clamp"])}
    _git(repo, "mv", "src/clamp.mjs", "src/bounds.mjs")
    _sub(repo, "src/bounds.mjs", *edit)
    _git(repo, "add", "-A")
    assert [f.kind for f in _state(repo, "N.md").findings] == [kind]


def test_one_of_two_names_that_moved_past_the_gate(repo):
    """The other one is still in the last commit where it was, and says nothing about this one."""
    (repo / "src/limits.py").write_text("LIMIT = 5\nFLOOR = 1\n")
    _note(repo, "Between `FLOOR` and `LIMIT`.")
    _commit(repo)
    (repo / "src/limits.py").write_text("FLOOR = 1\n")
    (repo / "src/numbers.py").write_text("LIMIT = 5\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    records = RecordStore.at(repo, V)
    b = records.stamps.latest("N.md").bindings["src/limits.py"]
    assert moves.moves(moves.CodeView(records.ws), f"{V}/N.md", "src/limits.py", b, lambda: sy.index_worktree(repo)) \
        == {"LIMIT": "src/numbers.py", "FLOOR": None}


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
