"""Stamp → check on the mini repo, what a report comes to, and the audit of a whole vault."""

import functools
import subprocess

import pytest

from asbuilt import astdiff, audit as au, checker as ck, cli, drift_io, gitx, stamp as stp, stamps as st
from asbuilt.checker import Finding, Report, ReportDisposition as Is
from asbuilt.workspace import RecordStore
from _helpers import STAMPS, V, _ack, _commit, _note, _sub, needs_drift


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


@needs_drift
def test_snapshot_notes_bind_nothing_and_never_block(mini_repo):
    repo, vault = mini_repo, "vault"
    for note in ("Reference/Review 2026-01-01.md", "Sessions/log.md"):  # glob-declared, frontmatter-declared
        r = stp.stamp(repo, vault, note, by="test")
        assert r.stamp.snapshot and r.stamp.bindings == {}
        rep = ck.check(repo, vault, note)
        assert rep.state == ck.SNAPSHOT and not ck.mechanically_benign(rep)
    a = repo / "src/pkg/a.py"
    a.write_text(a.read_text().replace("return x", "return -x"))  # baz changes; snapshots don't care
    assert ck.check(repo, vault, "Reference/Review 2026-01-01.md").state == ck.SNAPSHOT
    _git(repo, "checkout", "--", "src")


@needs_drift
def test_verify_reports_unreconciled_notes(mini_repo):
    repo, vault = mini_repo, "vault"
    stp.stamp(repo, vault, "Modules/a.md", by="test")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "stamps")
    states = {r.note: r.state for r in au.verify(repo, vault)}
    assert states["Modules/a.md"] == ck.FRESH and states.get("Sessions/log.md") in (ck.SNAPSHOT, None)
    a = repo / "src/pkg/a.py"
    a.write_text(a.read_text().replace("CONST = 1", "CONST = 3"))
    _git(repo, "commit", "-qam", "no-verify style change")
    assert {r.note: r.state for r in au.verify(repo, vault)}["Modules/a.md"] == ck.CHANGED
    _git(repo, "reset", "-q", "--hard", "HEAD~1")


@needs_drift
def test_constant_anchor_and_member_annotation(mini_repo):
    repo, vault = mini_repo, "vault"
    r = stp.stamp(repo, vault, "Modules/a.md", by="test")
    b = r.stamp.bindings
    # `CONST` binds the file, carrying its own member hash (P24); `Foo.bar` binds the class.
    assert "src/pkg/a.py" in b and "CONST" in b["src/pkg/a.py"].members
    assert "src/pkg/a.py#Foo" in b and {"Foo", "Foo.bar"} <= set(b["src/pkg/a.py#Foo"].members)
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "stamps")
    assert ck.check(repo, vault, "Modules/a.md").state == ck.FRESH

    # Change the constant's value → changed(body) for CONST with was/now.
    a = repo / "src/pkg/a.py"
    a.write_text(a.read_text().replace("CONST = 1", "CONST = 2"))
    rep = ck.check(repo, vault, "Modules/a.md")
    kinds = {(f.qualname, f.kind) for f in rep.findings}
    assert rep.state == ck.CHANGED and ("CONST", "body") in kinds
    const = next(f for f in rep.findings if f.qualname == "CONST")
    assert "CONST = 1" in const.was and "CONST = 2" in const.now
    assert not ck.mechanically_benign(rep)

    # A line added inside a module-level string constant: drift's file fingerprint misses this
    # (1b t5); the member hash must catch it on its own.
    a.write_text(a.read_text().replace("CONST = 2", "CONST = 1").replace("engine:\n  type: x", "engine:\n  label: y\n  type: x"))
    rep = ck.check(repo, vault, "Modules/a.md")
    assert rep.state == ck.CHANGED and ("TEMPLATE", "body") in {(f.qualname, f.kind) for f in rep.findings}
    assert not ck.mechanically_benign(rep)
    a.write_text(a.read_text().replace("engine:\n  label: y\n  type: x", "engine:\n  type: x").replace("CONST = 1", "CONST = 2"))

    # Revert; edit an unmentioned method's body → annotation only, mechanically benign.
    a.write_text(a.read_text().replace("CONST = 2", "CONST = 1").replace("return 0", "return 9"))
    rep = ck.check(repo, vault, "Modules/a.md")
    assert rep.state == ck.CHANGED and all(f.kind == "unchanged" for f in rep.findings)
    assert ck.mechanically_benign(rep)
    assert any("changed elsewhere" in f.detail for f in rep.findings)

    # Ack rules: ack needs a reason; update on an unchanged body is refused.
    with pytest.raises(stp.StampError):
        stp.stamp(repo, vault, "Modules/a.md", by="test", verdict=st.ACK)
    with pytest.raises(stp.StampError):
        stp.stamp(repo, vault, "Modules/a.md", by="test")
    stp.stamp(repo, vault, "Modules/a.md", by="test", verdict=st.ACK, reason="sibling method only")
    assert ck.check(repo, vault, "Modules/a.md").state == ck.FRESH
    _git(repo, "checkout", "--", "src")


# --- what a report comes to, and what the whole vault does


def _stamp(reason=""):
    return st.Stamp("N.md", "sha256:1", {}, {}, [], "2026-01-01T00:00:00Z", "t", st.INITIAL, reason)


_found = functools.partial(Finding, "a.py#f", "a.py", "f", was=None, now=None, note_lines=[3], base_commit=None)


@pytest.mark.unit
@pytest.mark.parametrize("state, reasons, kinds, says, editing", [
    (ck.FRESH, [], [], Is.FRESH, Is.FRESH),
    (ck.SNAPSHOT, ["dated record; not checked against code"], [], Is.SNAPSHOT, Is.SNAPSHOT),
    (ck.CHANGED, [], [astdiff.COMMENT_ONLY, "moved"], Is.BENIGN, Is.BENIGN),
    (ck.CHANGED, ["parse-error: b.py"], [astdiff.COMMENT_ONLY], Is.UNPARSED, Is.UNPARSED),
    (ck.CHANGED, ["anchor-not-in-drift-output: b.py#g"], [astdiff.COMMENT_ONLY], Is.UNKNOWN, Is.UNKNOWN),
    (ck.CHANGED, ["parse-error: b.py", "anchor-not-in-drift-output: b.py#g"], [astdiff.COMMENT_ONLY], Is.UNKNOWN, Is.UNKNOWN),
    (ck.CHANGED, ["parse-error: b.py"], ["body"], Is.ACTIONABLE, Is.ACTIONABLE),
    (ck.CHANGED, [], [astdiff.COMMENT_ONLY, "body"], Is.ACTIONABLE, Is.ACTIONABLE),
    (ck.CHANGED, [ck.NO_STAMP], [], Is.ACTIONABLE, Is.ACTIONABLE),
    (ck.CHANGED, [ck.EDITED], ["body"], Is.ACTIONABLE, Is.ACTIONABLE),
    (ck.BROKEN, [], [astdiff.COMMENT_ONLY], Is.ACTIONABLE, Is.ACTIONABLE),
    (ck.UNKNOWN, [ck.EDITED], [], Is.UNCOVERED, Is.EDITED_UNCOMMITTED),
    (ck.UNKNOWN, [ck.WAS_DATED], [], Is.UNCOVERED, Is.EDITED_UNCOMMITTED),
    (ck.UNKNOWN, [ck.EDITED, "parse-error: a.py"], [], Is.UNPARSED, Is.UNPARSED),
    (ck.UNKNOWN, [ck.EDITED, "anchor-not-in-drift-output: b.py#g"], [], Is.UNKNOWN, Is.UNKNOWN),
    (ck.UNKNOWN, ["unbound"], [], Is.UNBOUND, Is.UNBOUND),
    (ck.UNKNOWN, ["parse-error: a.py", "parse-error: b.py"], [], Is.UNPARSED, Is.UNPARSED),
    (ck.UNKNOWN, ["checker-error: drift not found: install it"], [], Is.CHECKER_ERROR, Is.CHECKER_ERROR),
    (ck.UNKNOWN, ["never-stamped"], [], Is.UNKNOWN, Is.UNKNOWN),
    (ck.UNKNOWN, ["note-missing"], [], Is.UNKNOWN, Is.UNKNOWN),
    (ck.UNKNOWN, ["doc-not-in-drift-output"], [], Is.UNKNOWN, Is.UNKNOWN),
    (ck.UNKNOWN, ["parse-error: a.py", "anchor-not-in-drift-output: b.py#g"], [], Is.UNKNOWN, Is.UNKNOWN),
])
def test_what_a_report_asks_for(state, reasons, kinds, says, editing):
    r = Report("N.md", state, reasons, [_found(kind=k) for k in kinds], _stamp())
    assert (ck.classify_report(r), ck.classify_report(r, editing=True)) == (says, editing)
    assert ck.mechanically_benign(r) == (says is Is.BENIGN)


@pytest.mark.unit
def test_a_note_that_was_only_bound_as_it_was_found_is_told_apart():
    assert ck.classify_report(Report("N.md", ck.FRESH, stamp=_stamp(st.FOUND))) is Is.FOUND_UNCHECKED
    assert ck.classify_report(Report("N.md", ck.CHANGED, findings=[_found(kind="body")], stamp=_stamp(st.FOUND))) is Is.ACTIONABLE
    assert {k for k in Is if k.holds} == {Is.FRESH, Is.FOUND_UNCHECKED, Is.UNBOUND, Is.UNPARSED}


@pytest.fixture
def every_kind(repo):
    """A vault with a note of each kind."""
    for name in ("good", "found", "comment", "body", "broken", "late"):
        (repo / f"src/pkg/{name}.py").write_text(f"def {name}_():\n    # c\n    return 1\n")
    (repo / "src/pkg/late.py").unlink()
    for name in ("good", "comment", "body", "broken", "late"):
        _note(repo, f"Uses `{name}_()`.", f"{name}.md")
    _note(repo, "Names no code.", "prose.md")
    _note(repo, "Was here.", "gone.md")
    (repo / V / "dated.md").write_text("---\nasbuilt: snapshot\n---\n# N\n\nUsed `body_()`.\n")
    _commit(repo)
    _note(repo, "Uses `found_()`.", "found.md")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    assert cli.main(["stamp", "--all"]) == 0
    _ack(repo, "good.md"); _ack(repo, "body.md"); _ack(repo, "body.md")
    _sub(repo, "src/pkg/comment.py", "# c", "# d")
    _sub(repo, "src/pkg/body.py", "return 1", "return 2")
    _sub(repo, "src/pkg/broken.py", "def broken_", "def broken_(")
    (repo / "src/pkg/late.py").write_text("def late_():\n    return 1\n")
    (repo / V / "gone.md").unlink()
    _note(repo, "Uses `foo()`, says somebody.", "A.md")
    _note(repo, "Uses `good_()`.", "unstamped.md")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    _note(repo, "Uses `bar()`, says somebody.", "B.md")
    return repo


def test_an_audit_says_what_every_note_asks_for(every_kind, monkeypatch):
    repo = every_kind
    kinds = {"A.md": Is.UNCOVERED, "B.md": Is.EDITED_UNCOMMITTED, "body.md": Is.ACTIONABLE, "broken.md": Is.UNPARSED, "comment.md": Is.BENIGN,
             "dated.md": Is.SNAPSHOT, "found.md": Is.FOUND_UNCHECKED, "gone.md": Is.UNKNOWN, "good.md": Is.FRESH, "late.md": Is.UNBOUND,
             "prose.md": Is.UNBOUND}
    before = {p: p.read_bytes() for p in (repo / "drift.lock", st.stamps_path(repo / V))}
    audit = au.audit_vault(RecordStore.at(repo, V))
    assert audit.dispositions == kinds and [r.note for r in audit.reports] == sorted(kinds) and audit.failed is None
    assert ([r.note for r in audit.benign], [r.note for r in audit.actionable], [*audit.uncovered]) == (["comment.md"], ["body.md"], ["A.md"])
    assert (audit.arrivals, audit.unchecked, audit.ack_counts) == ({}, [], {})  # nobody asked for those
    more = au.audit_vault(RecordStore.at(repo, V), include_arrivals=True, include_unchecked=True, include_ack_counts=True)
    assert more.reports == audit.reports == au.verify(repo, V)
    assert (more.arrivals, more.unchecked, more.ack_counts) == ({"late.md": ["late_()"]}, ["unstamped.md"], {"body.md": 2, "good.md": 1})
    assert {p: p.read_bytes() for p in before} == before

    def missing(_repo):
        raise drift_io.DriftMissing("drift not found")
    monkeypatch.setattr(drift_io, "binary", missing)
    failed = au.audit_vault(RecordStore.at(repo, V), include_arrivals=True, include_unchecked=True, include_ack_counts=True)
    assert failed.failed == "drift not found" and set(failed.dispositions.values()) == {Is.CHECKER_ERROR}
    assert (failed.benign, failed.actionable, failed.uncovered, failed.arrivals, failed.unchecked, failed.ack_counts) == ([], [], {}, {}, [], {})


def test_an_ack_says_what_it_did_once_git_has_it(every_kind, capsys):
    """All that it can say, a line for each kind. It was printed as the notes were gone through, and above the error if git took nothing."""
    repo = every_kind
    before = {p: p.read_bytes() for p in (repo / "drift.lock", st.stamps_path(repo / V))}
    (repo / ".git/index.lock").touch()
    assert cli.main(["ack"]) == 2
    out, err = capsys.readouterr()
    assert not out and "git can't stage them" in err
    (repo / ".git/index.lock").unlink()
    for p, was in before.items():
        p.write_bytes(was)
    assert cli.main(["ack"]) == 1
    out = capsys.readouterr().out
    says = ["acked and staged, because ", "stamped and staged, because no stamp was about their text", "bound and staged, because the code",
            "1 note was committed without the gate", "src/pkg/broken.py can't be parsed", "1 note needs you", "Edit each one that is now wrong"]
    assert [x for x in says if x not in out] == [] and [out.index(x) for x in says] == sorted(out.index(x) for x in says)
    assert set(gitx.changed_files(repo, cached=True)) == {"drift.lock", STAMPS}


def test_an_audit_of_a_sparse_checkout_is_the_one_of_a_full_one(every_kind, capsys):
    extras = {"include_arrivals": True, "include_unchecked": True, "include_ack_counts": True}
    full = au.audit_vault(RecordStore.at(every_kind, V), **extras)
    _git(every_kind, "sparse-checkout", "set", "--no-cone", "/*", "!/src/pkg/good.py", f"!/{V}/unstamped.md", f"!/{V}/body.md")
    assert not (every_kind / "src/pkg/good.py").exists() and not (every_kind / V / "body.md").exists()
    assert au.audit_vault(RecordStore.at(every_kind, V), **extras) == full
    capsys.readouterr()
    assert cli.main(["ack"]) == 1 and stp.never_stamped(["unstamped.md"]) in capsys.readouterr().out  # `ack` sees that note too


@pytest.mark.parametrize("edit", [("Uses", "It uses"), ("`gone_()`", "`foo()`")])
def test_what_was_not_compared_is_said_of_an_edited_note_too(repo, edit):
    """As only "edited" it was a note without a stamp for its text, and `ack` made one, with the file as it was."""
    (repo / "src/pkg/b.py").write_text("def new():\n    return 1\n\n\ndef gone_():\n    return 1\n")
    _note(repo, "Uses `new()` and `gone_()`.")
    _commit(repo)
    _sub(repo, f"{V}/N.md", *edit)
    _sub(repo, "src/pkg/b.py", "return 1\n\n\n", "return 2 +\n\n\n")
    _git(repo, "add", "-A"); _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    r = ck.check(repo, V, "N.md", compare_edited=True)
    assert (r.state, r.reasons) == (ck.UNKNOWN, [ck.EDITED, "parse-error: src/pkg/b.py"]) and ck.classify_report(r) is Is.UNPARSED


def test_whoever_needs_the_audit_gets_the_same_answer(every_kind, capsys):
    assert cli.main(["verify"]) == 1
    out = capsys.readouterr().out
    assert "11 stamped notes" in out and "(1 of the changed need nobody)" in out and "  CHANGED  body.md (body)" in out
    assert "`asbuilt ack` stamps it: A.md" in out and "`asbuilt ack` binds it: late.md (`late_()`)" in out and "binds it: unstamped.md" in out
    assert cli.main(["rebind"]) == 0
    out = capsys.readouterr().out
    assert "2 edited since their stamp, left for their commit: A.md, B.md" in out
    assert "2 left as they are, because code they name changed (or does not parse) and nobody has reconciled them (`asbuilt check <note>`): " \
           "body.md, broken.md" in out
    assert cli.main(["ack"]) == 1
    out = capsys.readouterr().out
    assert "past the gate): A.md" in out and "not checked, because src/pkg/broken.py can't be parsed: broken.md" in out
    assert "1 note needs you" in out and "body.md" in out
