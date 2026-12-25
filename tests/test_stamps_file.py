"""P37: the stamps file holds the stamps still in use, and survives branches being merged."""

import json
import subprocess

import pytest

from asbuilt import audit as au, checker as ck, drift_io, install, stamp as stp, stamps as st
from asbuilt.hooks import pre_commit
from _helpers import needs_drift


def _s(note: str, h: str, when: str, sig: str = "ab") -> st.Stamp:
    return st.Stamp(note, f"sha256:{h}", {"p.py#T": st.Binding(sig)}, {}, [], when, "me", st.INITIAL)


def _git(repo, *a, check=True):
    return subprocess.run(["git", "-C", str(repo), *a], check=check, capture_output=True, text=True).stdout


def _notes(vault) -> list[str]:
    return [json.loads(l)["note"] for l in st.stamps_path(vault).read_text().splitlines() if l]


@pytest.mark.unit
def test_a_new_stamp_replaces_the_notes_earlier_ones_and_keeps_note_order(tmp_path):
    for s in (_s("b.md", "1", "2026-01-01T00:00:00Z"), _s("d.md", "1", "2026-01-01T00:00:00Z"),
              _s("a.md", "1", "2026-01-02T00:00:00Z"), _s("c.md", "1", "2026-01-02T00:00:00Z"),
              _s("b.md", "2", "2026-01-03T00:00:00Z")):
        st.put(tmp_path, s)
    assert _notes(tmp_path) == ["a.md", "b.md", "c.md", "d.md"]
    assert st.load(tmp_path).latest("b.md").note_hash == "sha256:2"
    st.forget(tmp_path, "c.md")
    assert _notes(tmp_path) == ["a.md", "b.md", "d.md"]


@pytest.mark.unit
def test_time_decides_which_stamp_is_the_latest_not_the_order_in_the_file(tmp_path):
    new, old = _s("a.md", "new", "2026-02-01T00:00:00Z"), _s("a.md", "old", "2026-01-01T00:00:00Z")
    p = st.stamps_path(tmp_path)
    p.parent.mkdir()
    p.write_text(new.to_json() + "\n" + old.to_json() + "\n")  # a union merge can leave them this way round
    assert st.load(tmp_path).latest("a.md").note_hash == "sha256:new"


@pytest.mark.parametrize("union", [True, False])  # a pull request on GitHub ignores merge=union
def test_two_branches_that_stamp_neighbouring_notes_merge_without_conflict(tmp_path, union):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@t"); _git(tmp_path, "config", "user.name", "t")
    vault = tmp_path / "vault"
    if union:
        install.install_attributes(vault / ".asbuilt", install.Writer(tmp_path))
    for n in ("a.md", "b.md"):
        st.put(vault, _s(n, "1", "2026-01-01T00:00:00Z"))
    _git(tmp_path, "add", "-A"); _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "checkout", "-qb", "other")
    st.put(vault, _s("a.md", "other", "2026-01-02T00:00:00Z"))
    _git(tmp_path, "commit", "-qam", "stamp a")
    _git(tmp_path, "checkout", "-q", "main")
    st.put(vault, _s("b.md", "main", "2026-01-03T00:00:00Z"))
    _git(tmp_path, "commit", "-qam", "stamp b")
    _git(tmp_path, "merge", "-q", "other")  # raises on a conflict
    merged = st.load(vault)
    assert merged.latest("a.md").note_hash == "sha256:other" and merged.latest("b.md").note_hash == "sha256:main"


@pytest.mark.unit
def test_compact_keeps_what_the_lock_matches_and_drops_deleted_notes(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "a.md").write_text("# A\n")
    h = st.note_hash("# A\n").removeprefix("sha256:")
    lines = [_s("a.md", h, "2026-01-01T00:00:00Z", "old"), _s("a.md", h, "2026-01-02T00:00:00Z", "locked"),
             _s("a.md", h, "2026-01-03T00:00:00Z", "newest"), _s("gone.md", "1", "2026-01-01T00:00:00Z")]
    p = st.stamps_path(vault)
    p.parent.mkdir()
    p.write_text("".join(s.to_json() + "\n" for s in lines))
    assert st.compact(vault, {("vault/a.md", "p.py#T"): "locked"}, "vault") == (4, 1)
    assert [s.bindings["p.py#T"].sig for s in st.load(vault).for_note("a.md")] == ["locked"]  # what check compares with


@needs_drift
def test_rebind_records_nothing_when_nothing_changed(mini_repo):
    stp.stamp(mini_repo, "vault", "Modules/a.md", by="test")
    before = st.stamps_path(mini_repo / "vault").read_bytes()
    assert au.rebind(mini_repo, "vault", reason="again") == ([], [], [], 1, {}, [], {}, {}, [], [])
    assert st.stamps_path(mini_repo / "vault").read_bytes() == before


@needs_drift
def test_the_gate_forgets_deleted_and_renamed_notes(mini_repo, monkeypatch):
    for n in ("Modules/a.md", "Concepts/idea.md"):
        stp.stamp(mini_repo, "vault", n, by="test")
    _git(mini_repo, "add", "-A"); _git(mini_repo, "commit", "-qm", "stamps")
    _git(mini_repo, "mv", "vault/Modules/a.md", "vault/Modules/a-new.md")
    _git(mini_repo, "rm", "-q", "vault/Concepts/idea.md")
    monkeypatch.chdir(mini_repo)
    assert pre_commit.main() == 0
    assert {d for d, _ in drift_io.lock(mini_repo)} == {"vault/Modules/a-new.md"}
    assert {r.note: r.state for r in au.verify(mini_repo, "vault")} == {"Modules/a-new.md": ck.FRESH}
    _git(mini_repo, "commit", "-qm", "moved")
    assert _git(mini_repo, "status", "--porcelain", "-uno") == ""  # the lock and the stamps were staged with it


@pytest.mark.parametrize("vault_rel", ["docs", ""])
def test_which_commits_changed_the_stamps_of_a_note(tmp_path, vault_rel):
    """Also one that only puts a new stamp in the place of the old."""
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "diff.renames", "true")
    name = 'C (1+1) [ä] "b".md'
    stamps, commits = {n: _s(n, "1", "1") for n in ("A.md", "Abmd", name)}, []

    def commit(**changed):
        for n, when in changed.items():
            n = {"A": "A.md", "B": "Abmd", "C": name}[n]
            stamps[n] = _s(n, "1", when)
        p = tmp_path / vault_rel / ".asbuilt/stamps.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("".join(s.to_json() + "\n" for s in stamps.values()))
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
        commits.append(_git(tmp_path, "rev-parse", "HEAD").strip())
    commit()
    commit(A="2", C="2")
    commit(B="3")
    commit(C="5")
    commit(A="6")
    first, second, *_, c, a = commits
    assert st.changes(tmp_path, vault_rel, "A.md", first) == [a, second]
    assert st.changes(tmp_path, vault_rel, name, first) == [c, second]
    assert st.changes(tmp_path, vault_rel, name, c) == [] == st.changes(tmp_path, vault_rel, "D.md", first)


GOOD = st.Stamp("A.md", "sha256:1", {"a.py#f": st.Binding("0011", "2233", ["f"], {"f": "py3:4455"})}, {"a.py#f": [["f()", 3]]}, [], "2026-01-01T00:00:00Z", "t", st.ACK, "r")


@pytest.mark.unit
@pytest.mark.parametrize("damage", [
    lambda l: l[:-1], lambda l: l[:60], lambda l: l[:l.index("]") + 1] + "}", lambda l: l + "}", lambda l: l.replace('"a.py#f":{', '"a.py#f":', 1),
    lambda l: "null", lambda l: "[1]", lambda l: "7", lambda l: "", lambda l: '{"note":"A.md"}', lambda l: '{"v":"3","note":"A.md"}', lambda l: "[" * 100_000,
    *(lambda l, k=k: json.dumps({x: v for x, v in json.loads(l).items() if x != k}) for k in ("note", "note_hash", "bindings", "mentions", "unresolved", "stamped", "by", "verdict")),
    *(lambda l, k=k, v=v: json.dumps(json.loads(l) | {k: v}) for k, v in [
        ("v", None), ("note", None), ("note", ["A.md"]), ("note_hash", 1), ("bindings", []), ("bindings", {"a.py#f": None}), ("bindings", {"a.py#f": {}}),
        ("bindings", {"a.py#f": {"fp": "drift:0", "deco": "", "qualnames": ["f"], "members": ["f"]}}),
        ("bindings", {"a.py#f": {"fp": "drift:0", "deco": "", "qualnames": ["f"], "members": [["f", 1]]}}),
        ("bindings", {"a.py#f": {"fp": "drift:0", "deco": "", "qualnames": [1], "members": []}}),
        *(("bindings", {"a.py#f": {"fp": "drift:0", "deco": "", "qualnames": [], "members": []} | {k: x}}) for k in ("fp", "deco") for x in (0, None, [], {}, ["drift:0"])),
        ("mentions", []), ("mentions", {"a.py#f": 1}), ("mentions", {"a.py#f": [["f()"]]}), ("mentions", {"a.py#f": [["f()", "3"]]}),
        ("unresolved", None), ("dangling", "f"), ("ambiguous", [1]), ("stamped", 5), ("reason", None), ("snapshot", 1), ("acks", "1")]),
])
def test_a_damaged_stamp_is_unreadable_and_nothing_else(damage):
    """A cut-off line ended `verify` and `brief` with a traceback, and one that somebody edited could end anything that read it."""
    line = GOOD.to_json()
    assert st.Stamp.from_json(line) == st.Stamp.from_json(line.encode()) == GOOD
    for form in (damage(line), damage(line).encode()):
        with pytest.raises(st.Unreadable):
            st.Stamp.from_json(form)


@pytest.mark.unit
def test_a_line_that_is_not_utf_8_is_unreadable():
    with pytest.raises(st.Unreadable):
        st.Stamp.from_json(GOOD.to_json().encode().replace(b"A.md", b"\xe9.md"))


@pytest.mark.unit
def test_a_hash_that_is_not_utf_8_is_unreadable_too_when_its_note_is_gone(tmp_path):
    """Such a stamp may be of a note that has another name now, and its hash is what tells."""
    (tmp_path / "B.md").write_text("b")
    st.stamps_path(tmp_path).parent.mkdir(parents=True)
    st.stamps_path(tmp_path).write_bytes(GOOD.to_json().encode().replace(b"sha256:1", b"sha256:\xe9") + b"\n")
    for reads in (lambda: st.load(tmp_path), lambda: st.former_names(tmp_path, "B.md")):
        with pytest.raises(st.Unreadable, match="the stamp of A.md in stamps.jsonl is damaged"):
            reads()


@pytest.mark.unit
def test_every_line_is_looked_at_and_few_are_parsed(tmp_path, monkeypatch):
    """A vault of a thousand notes has thousands of lines after a merge, and most commands ask about one note."""
    p = st.stamps_path(tmp_path)
    p.parent.mkdir(parents=True)
    lines = [GOOD.to_json().replace('"A.md"', f'"N{i}.md"') for i in range(20)]
    p.write_text("\n".join(lines) + "\n")
    parsed = []
    real = st.Stamp.from_json.__func__
    monkeypatch.setattr(st.Stamp, "from_json", classmethod(lambda cls, line: parsed.append(line) or real(cls, line)))
    assert st.load(tmp_path, as_written=True).latest("N3.md") and len(parsed) == 1
    for old in (lines[7].replace('"v":3', '"v":2'), lines[7].replace('{"v":3,', "{"), lines[7].replace("py3:", "py2:"), lines[7].replace("py3:", "ast:"),
                lines[7].replace("py3:", ""), json.dumps(json.loads(lines[7]) | {"v": 1}), lines[7][:-1]):
        p.write_text("\n".join([*lines[:7], old, *lines[8:]]) + "\n")
        with pytest.raises(st.Unreadable, match="N7.md"):
            st.load(tmp_path, as_written=True)
