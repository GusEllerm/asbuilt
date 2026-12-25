"""What a merge, a rebase, a squash, a shallow clone or a `git commit <path>` does to the records: a real
change must stay a change, and what either branch bound must stay bound."""

import json
import subprocess
import sys
import tempfile

import pytest

from asbuilt import checker as ck, cli, config, drift_io, gitx, stamp as stp, stamps as st
from asbuilt.hooks import pre_commit
from asbuilt.moves import CodeView
from asbuilt.workspace import RecordStore
from _helpers import STAMPS, V, _ack, _commit, _git, _state, _sub, _verify


def _note(r, name, text):
    (r / V / name).write_text(f"# {name}\n\n{text}\n")


def _merge(r, branch="side"):
    _git(r, "merge", "-q", branch, "-m", "m")


@pytest.fixture
def files(repo):
    (repo / "limits.ts").write_text("export const LIMIT = 10;\nexport const cap = (n: number) => Math.min(n, LIMIT);\n")
    (repo / "web").mkdir()
    (repo / "web/style.css").write_text("a { color: red }\n")
    _commit(repo)
    return repo


@pytest.mark.parametrize("how", ["merge", "rebase", "squash"])
@pytest.mark.parametrize("path, a, b", [("limits.ts", "Math.min", "Math.max"), ("web/style.css", "red", "blue")])
def test_a_note_and_a_change_from_two_branches(files, how, path, a, b):
    """The commit that brings the binding in already has the other branch's code, so comparing with that
    commit said that nothing had changed."""
    _git(files, "checkout", "-qb", "side")
    _note(files, "N.md", f"See `{path}`.")
    _commit(files)
    _git(files, "checkout", "-q", "main")
    _sub(files, path, a, b)
    _commit(files)
    if how == "merge":
        _merge(files)
    elif how == "rebase":
        _git(files, "checkout", "-q", "side")
        _git(files, "rebase", "-q", "main")
    else:
        _git(files, "merge", "-q", "--squash", "side")
        _git(files, "commit", "-qm", "squash")
    assert _verify() == 1
    p = files / path
    p.write_text(p.read_text() + ("// c\n" if path.endswith("ts") else "/* c */\n"))
    _commit(files, blocked=True)  # a comment on top doesn't clear it


def test_a_shallow_clone_sees_what_a_full_one_does(files, tmp_path, monkeypatch):
    _note(files, "N.md", "See `limits.ts` and `foo()`.")
    _commit(files)
    _sub(files, "limits.ts", "Math.min", "Math.max")
    _git(files, "commit", "-qam", "skipped the gate")
    assert _verify() == 1
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{files}", str(tmp_path / "shallow")], check=True)
    monkeypatch.chdir(tmp_path / "shallow")
    assert _verify() == 1


def test_a_comment_does_not_clear_a_change_that_came_with_a_merge(repo, capsys):
    _git(repo, "checkout", "-qb", "side")
    _note(repo, "N.md", "Uses `foo()`.")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _ack(repo, "A.md")
    _commit(repo)
    _merge(repo)
    r = _state(repo, "N.md")
    assert (r.state, r.findings[0].kind) == (ck.CHANGED, "body") and "return x\n" in r.findings[0].was + "\n"  # from the branch
    _sub(repo, "src/pkg/a.py", "# c1", "# c1, really")
    _commit(repo, blocked=True)


def test_each_branchs_edit_keeps_what_it_bound(repo):
    p = repo / "src/pkg/a.py"
    p.write_text(p.read_text() + "\n\ndef car():\n    return 1\n\n\ndef dog():\n    return 1\n")
    (repo / V / "A.md").write_text("# A\n\nFirst.\n\n1\n\n`car()`\n\n`dog()`\n\n3\n\nLast.\n")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, f"{V}/A.md", "First.", "Uses `foo()`.")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, f"{V}/A.md", "Last.", "Uses `bar()`.")
    _commit(repo)
    _merge(repo)  # clean: drift.lock has both, and each branch's stamp only its own
    assert _verify() == 0
    before = {n: _state(repo, n).state for n in ("A.md", "B.md")}
    stp.compact(repo, V)
    for name in ("return x", "return y"):
        _sub(repo, "src/pkg/a.py", name, name + " + 1")
        assert ck.check(repo, V, "A.md", compare_edited=True).state == ck.CHANGED
        _sub(repo, "src/pkg/a.py", name + " + 1", name)
    assert before == {n: _state(repo, n).state for n in ("A.md", "B.md")} and _verify() == 0


def test_an_ack_on_one_branch_counts_for_an_edit_on_the_other(repo):
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, f"{V}/A.md", "# A", "# A, renamed")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _ack(repo, "A.md")
    _commit(repo)
    _merge(repo)
    assert _state(repo).state == ck.FRESH and _verify() == 0


def test_a_decorator_ack_survives_another_ack(repo):
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, "src/pkg/a.py", "def foo", "@staticmethod\ndef foo")
    _ack(repo, "A.md")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, f"{V}/A.md", "Uses", "Uses ")  # another stamp of A, newer, without the decorator
    _commit(repo)
    subprocess.run(["git", "merge", "-q", "side", "-m", "m"], capture_output=True, check=True)
    assert _verify() == 0


def test_a_conflict_settled_for_one_side(repo, capsys):
    p = repo / STAMPS
    p.write_text("\n".join(l for l in p.read_text().split("\n") if '"note":"A.md"' not in l))
    _git(repo, "commit", "-qam", "took theirs")
    assert _verify() == 1 and "its stamp is missing" in capsys.readouterr().out
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo, blocked=True)
    assert "Restore its line" in capsys.readouterr().out
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    lock = repo / "drift.lock"
    blocks = lock.read_text().split("\n\n")
    lock.write_text("\n\n".join(b for b in blocks if "B.md" not in b) + "\n")
    _git(repo, "commit", "-qam", "took theirs")
    assert _verify() == 0  # nothing changed: looked up without the lock
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    _commit(repo, blocked=True)


def test_unparsed_files_are_compared_without_the_lock(files):
    _note(files, "N.md", "See `web/style.css`.")
    _commit(files)
    lock = files / "drift.lock"
    lock.write_text("\n\n".join(b for b in lock.read_text().split("\n\n") if "style.css" not in b) + "\n")
    _git(files, "commit", "-qam", "took theirs")
    assert _state(files, "N.md").state == ck.FRESH
    _sub(files, "web/style.css", "red", "blue")
    assert _state(files, "N.md").state == ck.CHANGED


# --- git commit <path>

@pytest.fixture
def hooked(repo):
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m asbuilt.cli hook pre-commit\n')
    hook.chmod(0o755)
    return repo


def _real(r, *a):
    p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", *a], cwd=r, capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def test_committing_one_path_keeps_the_stamp(hooked):
    _note(hooked, "N.md", "Uses `foo()`.")
    _git(hooked, "add", "-A")
    assert _real(hooked, f"{V}/N.md")[0] == 0
    (hooked / "README").write_text("x\n")
    _git(hooked, "add", "README")
    assert _real(hooked)[0] == 0
    assert '"note":"N.md"' in gitx.blob_at(hooked, "HEAD", STAMPS) and "N.md" in gitx.blob_at(hooked, "HEAD", "drift.lock")
    assert gitx.changed_files(hooked) == [] and gitx.changed_files(hooked, cached=True) == []


def test_committing_one_path_after_an_ack_says_how(hooked):
    _sub(hooked, "src/pkg/a.py", "return x", "return x + 1")
    _ack(hooked, "A.md")
    _git(hooked, "add", "-A")
    rc, out = _real(hooked, "src/pkg/a.py")
    assert rc == 1 and "commits only what it names" in out
    rc, out = _real(hooked, "src/pkg/a.py", "drift.lock", STAMPS)
    assert rc == 0, out
    assert _verify() == 0


def test_a_blocked_commit_leaves_no_records_behind(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _note(repo, "N.md", "Uses `foo()`.")
    _git(repo, "add", "-A")
    records = lambda: ((repo / STAMPS).read_bytes(), (repo / "drift.lock").read_bytes(), gitx.run(repo, "ls-files", "-s"))
    before = records()
    _commit(repo, blocked=True)  # it had stamped N in its copy
    assert records() == before and not list((tmp_path / "tmp").iterdir())
    _git(repo, "checkout", "HEAD", "--", "src")
    _commit(repo)
    assert _verify() == 0


def test_records_that_were_never_committed(repo, capsys):
    _git(repo, "rm", "-q", "--cached", "drift.lock", STAMPS)
    _git(repo, "commit", "-qm", "as after init, with one note stamped by hand")
    (repo / "README").write_text("x\n")
    _commit(repo, "README")
    _sub(repo, f"{V}/A.md", "Uses", "Now uses")
    _commit(repo, f"{V}/A.md", blocked=True)
    assert "git add drift.lock" in capsys.readouterr().out


# --- notes that change what they are

def test_an_earlier_text_put_back_is_an_edit_like_any_other(repo):
    old, stamps = (repo / V / "A.md").read_text(), (repo / STAMPS).read_text()
    _sub(repo, f"{V}/A.md", "Uses", "Now uses")
    _commit(repo)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _ack(repo, "A.md")
    (repo / STAMPS).write_text(stamps + "\n" + (repo / STAMPS).read_text())  # a file from before 0.2.3 has both
    _commit(repo)
    (repo / V / "A.md").write_text(old)
    _commit(repo)
    assert _state(repo).state == ck.FRESH and _verify() == 0
    _sub(repo, "src/pkg/a.py", "return x", "return 2 * x")
    _commit(repo, blocked=True)


def test_a_note_that_is_no_longer_a_dated_record(repo):
    note = repo / V / "N.md"
    note.write_text("---\nasbuilt: snapshot\n---\n# N\n\nUses `foo()`.\n")
    _commit(repo)
    note.write_text("---\ntype: x\n---\n# N\n\nUses `foo()`.\n")
    assert _state(repo, "N.md").state == ck.UNKNOWN
    _commit(repo)
    assert _state(repo, "N.md").state == ck.FRESH
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    assert _state(repo, "N.md").state == ck.CHANGED


def test_a_rename_vouches_for_nothing(repo, capsys):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "commit", "-qam", "skipped the gate")
    (repo / V / "Sub").mkdir()
    _git(repo, "mv", f"{V}/A.md", f"{V}/Sub/A.md")
    _git(repo, "mv", f"{V}/B.md", f"{V}/Sub/B.md")
    _commit(repo)
    assert "its edit counts as the answer" not in capsys.readouterr().out and _verify() == 1
    r = _state(repo, "Sub/A.md")
    assert (r.state, r.findings[0].kind, _state(repo, "Sub/B.md").state) == (ck.CHANGED, "body", ck.FRESH)
    assert {d for d, _ in drift_io.lock(repo)} == {f"{V}/Sub/A.md", f"{V}/Sub/B.md"} and st.load(repo / V).notes() == ["Sub/A.md", "Sub/B.md"]


def test_the_vault_is_spelled_as_it_is_on_disk(repo):
    (repo / "link").symlink_to("docs")
    assert config.vault_path(repo, "link/vault") == V and config.vault_path(repo, "new/vault") == "new/vault"
    if (repo / "DOCS").exists():  # a case-insensitive disk
        assert config.vault_path(repo, "Docs/Vault") == V


def test_rebind_leaves_a_note_whose_file_does_not_parse(repo, capsys):
    _sub(repo, "src/pkg/a.py", "def bar", "def bar(")
    assert cli.main(["rebind"]) == 0
    assert "2 left as they are" in capsys.readouterr().out
    assert st.load(repo / V).latest("A.md").bindings


def test_a_file_that_does_not_parse_is_named(repo, capsys):
    _sub(repo, "src/pkg/a.py", "def bar", "def bar(")
    _commit(repo)
    assert "not checked, because src/pkg/a.py can't be parsed: A.md, B.md" in capsys.readouterr().out
    assert _verify() == 0 and "can't be parsed" in capsys.readouterr().out


# --- what a note was checked as, when the newest stamp is the other branch's ---

PAD = "One.\n\nTwo.\n\nThree.\n\nFour.\n\nFive."


def _later(r, value=1):
    (r / "src/pkg/later.py").write_text(f"def later():\n    return {value}\n")


def _older_than_the_rest(r, note="N.md"):
    """Stamps made in one second have no order; give the branch's own the earlier time."""
    p = r / STAMPS
    p.write_text("".join(l + "\n" for l in p.read_text().splitlines() if l).replace("T", "T", 1))
    s = st.load(r / V).latest(note)
    s.stamped = "2026-01-01T00:00:00Z"
    st.put(r / V, s)


@pytest.fixture
def two_branches(repo):
    """N on `side` also names `later()`; on main, which acked N since for `foo`, `later()` has arrived."""
    _note(repo, "N.md", f"Uses `foo()`.\n\n{PAD}")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, f"{V}/N.md", "Five.", "Five calls `later()`.")
    _commit(repo)
    _older_than_the_rest(repo)
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    return repo


def test_a_name_one_branch_waits_for_and_the_other_brings(two_branches, capsys):
    r = two_branches
    _later(r)
    _sub(r, "src/pkg/a.py", "return x", "return x + 1")
    for n in ("A.md", "N.md"):
        _ack(r, n)
    _commit(r)
    _merge(r)
    assert st.load(r / V).latest("N.md").unresolved == [] and _verify() == 0
    assert "`asbuilt ack` binds it: N.md (`later()`)" in capsys.readouterr().out
    assert cli.main(["ack"]) == 0
    _later(r, 2)
    _commit(r, blocked=True)


def test_a_name_that_arrives_after_the_merge(two_branches):
    r = two_branches
    _sub(r, "src/pkg/a.py", "return x", "return x + 1")
    for n in ("A.md", "N.md"):
        _ack(r, n)
    _commit(r)
    _merge(r)
    _later(r)
    _commit(r)
    assert "src/pkg/later.py#later" in st.load(r / V).latest("N.md").bindings


@pytest.mark.parametrize("bare_ack", [True, False])
def test_a_text_that_two_branches_wrote_together(two_branches, capsys, bare_ack):
    r = two_branches
    _sub(r, f"{V}/N.md", "# N.md", "# N, on main")
    _commit(r)
    _merge(r)
    assert _verify() == 0 and "no stamp is about what 1 note says now" in capsys.readouterr().out
    if bare_ack:
        assert cli.main(["ack"]) == 0 and "stamped and staged, because no stamp was about their text" in capsys.readouterr().out
        assert _state(r, "N.md").state == ck.FRESH and st.load(r / V).latest("N.md").acks == 0
        _commit(r)
    _later(r)
    _commit(r)
    assert _state(r, "N.md").state == ck.FRESH and "src/pkg/later.py#later" in st.load(r / V).latest("N.md").bindings


def test_code_that_only_the_older_stamp_binds(repo, capsys):
    """drift.lock settled for one side: the other side's stamp is the only record left of what it bound."""
    _later(repo)
    _note(repo, "N.md", f"Uses `foo()`.\n\n{PAD}")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, f"{V}/N.md", "Five.", "Five calls `later()`.")
    _commit(repo)
    _older_than_the_rest(repo)
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    for n in ("A.md", "N.md"):
        _ack(repo, n)
    _commit(repo)
    ours = (repo / "drift.lock").read_text()
    subprocess.run(["git", "merge", "-q", "side", "-m", "m"], capture_output=True)
    (repo / "drift.lock").write_text(ours)
    _git(repo, "add", "-A")
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "m", "--no-verify"], capture_output=True)
    assert _verify() == 0
    _later(repo, 2)
    capsys.readouterr()
    _commit(repo, blocked=True)
    assert "src/pkg/later.py#later: " in capsys.readouterr().out


@pytest.fixture
def four_branches(repo):
    """Each names one more function in N, and all merge without a conflict: what N bound before stands between
    the four new bindings in drift.lock."""
    n = range(4)
    for i in n:
        (repo / f"src/pkg/m{i}.py").write_text("".join(f"def {f}{i}():\n    return {i}\n\n\n" for f in ("aa", "fn", "zz")))
    _note(repo, "N.md", "\n\n".join(f"Part {i}.\n\nText.\n\n`aa{i}()` and `zz{i}()`.\n\nText." for i in n))
    _commit(repo)
    for i in n:
        _git(repo, "checkout", "-qb", f"b{i}", "main")
        _sub(repo, f"{V}/N.md", f"Part {i}.", f"Part {i} is `fn{i}()`.")
        _commit(repo)
    _git(repo, "checkout", "-q", "main")
    for i in n:
        _merge(repo, f"b{i}")
    return repo


@pytest.mark.parametrize("compacted", [False, True])
def test_four_branches_that_each_bound_something(four_branches, compacted):
    r = four_branches
    assert len(st.load(r / V).for_note("N.md")) == 4
    if compacted:
        stp.compact(r, V)
        assert len(st.load(r / V).for_note("N.md")) == 1
        _commit(r)
    for i in range(4):
        _sub(r, f"src/pkg/m{i}.py", f"def fn{i}():\n    return {i}", f"def fn{i}():\n    return {i} + 1")
        _commit(r, blocked=True)
        _git(r, "checkout", "HEAD", "--", f"src/pkg/m{i}.py")


def test_a_binding_that_only_the_lock_has(repo, capsys):
    """stamps.jsonl settled for one side, drift.lock with both: something bound this, and nothing says to what."""
    _note(repo, "N.md", "Uses `foo()`.")
    _commit(repo)
    _note(repo, "N.md", "Uses `foo()` and `bar()`.")
    drift_io.link(repo, f"{V}/N.md", "src/pkg/a.py#bar")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "as a merge leaves it")
    assert _verify() == 1 and "drift.lock binds it, but its stamp is missing" in capsys.readouterr().out
    stp.compact(repo, V)
    assert _verify() == 1  # which must not tidy the evidence away
    assert cli.main(["ack", "N.md", "-m", "read it"]) == 0 and _verify() == 0


def test_a_rename_after_a_merge_keeps_both_stamps(repo):
    _note(repo, "N.md", "Uses `foo()` and `bar()`.")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    for n in ("A.md", "N.md"):
        _ack(repo, n)
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    for n in ("B.md", "N.md"):
        _ack(repo, n)
    _commit(repo)
    _merge(repo)
    assert _verify() == 0
    _git(repo, "mv", f"{V}/N.md", f"{V}/M.md")
    _commit(repo)
    assert _verify() == 0 and st.load(repo / V).for_note("N.md") == [] and len(st.load(repo / V).for_note("M.md")) == 2


def test_a_rename_of_a_text_no_stamp_has_vouches_for_nothing(two_branches):
    r = two_branches
    _sub(r, f"{V}/N.md", "# N.md", "# N, on main")
    _commit(r)
    _merge(r)
    _sub(r, "src/pkg/a.py", "return x", "return x + 1")
    _git(r, "commit", "-qam", "past the gate")
    assert _state(r, "N.md").state != ck.FRESH
    _git(r, "mv", f"{V}/N.md", f"{V}/M.md")
    _git(r, "add", "-A")
    pre_commit.main()
    assert ck.check(r, V, "M.md", compare_edited=True).state == ck.CHANGED


def test_an_expired_until_that_one_branch_answered(repo):
    (repo / "src/pkg/m.py").write_text("def mid():\n    return 1\n")
    _note(repo, "N.md", "No report until `m.py#later`. Uses `foo()` and `mid()`.")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    (repo / "src/pkg/m.py").write_text("def mid():\n    return 1\n\n\ndef later():\n    return 1\n")
    _ack(repo, "N.md")
    _commit(repo)
    _older_than_the_rest(repo)
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    for n in ("A.md", "N.md"):
        _ack(repo, n)
    _commit(repo)
    _git(repo, "merge", "-q", "side", "-m", "m")
    assert _verify() == 0 and st.load(repo / V).latest("N.md").unresolved == ["m.py#later"]


# --- a merge, or a branch that is asked once ---

def test_an_edit_settles_nothing_in_silence(repo, capsys):
    """`gate: branch`: the note waits for `foo`, and is edited in a commit that changes that file elsewhere."""
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "gate": "branch"}')
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo)
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    _sub(repo, f"{V}/A.md", "Uses", "It uses")
    capsys.readouterr()
    _commit(repo)
    assert "A.md was waiting on src/pkg/a.py#foo, and its edit counts as the answer" in capsys.readouterr().out
    _sub(repo, "src/pkg/a.py", "return x + 1", "return x + 2")
    _sub(repo, f"{V}/A.md", "It uses", "It also uses")
    _commit(repo)
    assert "was waiting" not in capsys.readouterr().out  # that change is this commit's own


def test_a_merge_commit_settles_nothing_in_silence(repo, capsys):
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "gate": "branch"}')
    (repo / "x.txt").write_text("a\n")
    (repo / V / "A.md").unlink()
    _note(repo, "N.md", f"Uses `foo()`.\n\n{PAD}")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, f"{V}/N.md", "Five.", "Five, on side.")
    (repo / "x.txt").write_text("b\n")
    _commit(repo)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo)  # N waits
    _git(repo, "checkout", "-q", "main")
    _sub(repo, f"{V}/N.md", "# N.md", "# N, on main")
    (repo / "x.txt").write_text("c\n")
    _commit(repo)
    subprocess.run(["git", "merge", "-q", "side"], capture_output=True)  # a conflict in x.txt
    (repo / "x.txt").write_text("d\n")
    _git(repo, "add", "-A")
    capsys.readouterr()
    pre_commit.main()
    assert "N.md was waiting on src/pkg/a.py#foo" in capsys.readouterr().out


# --- a sparse checkout ---

def test_code_left_out_of_a_sparse_checkout_is_not_gone(repo, capsys):
    (repo / "lib").mkdir()
    (repo / "lib/b.py").write_text("def far():\n    return 1\n")
    _note(repo, "N.md", "Uses `far()` and `foo()`.")
    _commit(repo)
    _git(repo, "sparse-checkout", "set", "src", "docs", ".asbuilt")
    assert not (repo / "lib").exists() and _verify() == 0
    _sub(repo, "src/pkg/a.py", "c1", "c2")
    _commit(repo)
    assert cli.main(["ack", "N.md", "-m", "read it"]) == 0
    assert set(st.load(repo / V).latest("N.md").bindings) == {"lib/b.py#far", "src/pkg/a.py#foo"} and _verify() == 0
    capsys.readouterr()
    assert cli.main(["rebind"]) == 2 and "this checkout is sparse" in capsys.readouterr().err


def test_compact_keeps_the_stamps_of_notes_that_a_sparse_checkout_leaves_out(repo, capsys):
    (repo / V / "Modules").mkdir()
    _note(repo, "Modules/M.md", "Uses `foo()`.")
    _commit(repo)
    _git(repo, "sparse-checkout", "set", "--no-cone", "/*", f"!/{V}/Modules/")
    before = [(repo / f).read_bytes() for f in ("drift.lock", f"{V}/.asbuilt/stamps.jsonl")]
    assert not (repo / V / "Modules").exists()
    assert cli.main(["compact"]) == 2 and "this checkout is sparse" in capsys.readouterr().err
    assert [(repo / f).read_bytes() for f in ("drift.lock", f"{V}/.asbuilt/stamps.jsonl")] == before


def test_a_sparse_checkout_reads_the_same_everywhere(repo, capsys):
    (repo / "lib").mkdir()
    (repo / "lib/b.py").write_text("def far():\n    return 1\n")
    _note(repo, "N.md", "Uses `far()` and `foo()`.")
    _commit(repo)
    _git(repo, "sparse-checkout", "set", "src", "docs", ".asbuilt")
    capsys.readouterr()
    assert cli.main(["check", "N.md"]) == 0 and "FRESH" in capsys.readouterr().out
    assert cli.main(["coverage"]) == 0 and "far()" not in capsys.readouterr().out
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")  # an edit here, not staged: seen, and nothing else is
    assert cli.main(["affected"]) == 0
    out = capsys.readouterr().out
    assert "CHANGED  N.md (body)" in out and "BROKEN" not in out


@pytest.mark.parametrize("cone", [True, False])
def test_a_sparse_checkout_without_the_settings_goes_by_all_of_them(repo, cone, capsys):
    """Every command asked which folder holds the notes. With only that from git, `gen()` would count as checked, the log would need
    somebody and the brief would begin with another note."""
    (repo / "gen").mkdir()
    (repo / "gen/g.py").write_text("def gen():\n    return 1\n")
    for name, text in (("N.md", "Uses `foo()` and `gen()`."), ("Log.md", "`bar()` was new."), ("Front.md", "## Status\n\nAll well."), ("Home.md", "## Status\n\nOld.")):
        _note(repo, name, text)
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "ignore_paths": ["gen/**"], "snapshot_globs": ["Log*"], "memory": {"home": "Front.md"}}))
    _commit(repo)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _sub(repo, "src/pkg/a.py", "c1", "c2")
    _git(repo, "commit", "-qnam", "past the gate")
    commands = [["verify"], ["verify", "--json"], ["check", "N.md"], ["affected"], ["coverage"], ["brief"], ["brief", "foo"]]

    def says():
        capsys.readouterr()
        return [(cli.main(c), capsys.readouterr()) for c in commands]
    full = says()
    assert "CHANGED  N.md" in full[0][1].out and "Status, from docs/vault/Front.md" in full[5][1].out
    _git(repo, "sparse-checkout", "set", *(("src", "docs", "gen") if cone else ("--no-cone", "/*", "!/.asbuilt/")))
    assert not (repo / ".asbuilt").exists() and says() == full
    for command in (["init"], ["init", "--vault", V]):  # it would write settings that have only the vault
        assert cli.main(command) == 2 and "`git sparse-checkout add .asbuilt` brings it here" in capsys.readouterr().err
    assert not (repo / ".asbuilt").exists()
    assert cli.main(["ack", "N.md", "-m", "read it"]) == 0 and not any("gen/" in t for t in st.load(repo / V).latest("N.md").bindings)
    _git(repo, "sparse-checkout", "add", ".asbuilt")
    assert cli.main(["init", "--no-claude", "--no-agents-block"]) == 0 and json.loads((repo / ".asbuilt/config.json").read_text())["snapshot_globs"] == ["Log*"]


# --- several names of one file ---

TWO_IN_ONE = [
    ("src/pkg/conf.py", "TIMEOUT = 3\n\n\n\n\n\nRETRIES = 5\n", "TIMEOUT", "RETRIES", ("= 3", "= 30"), ("= 5", "= 50")),
    ("src/pkg/s.py", "class S:\n    def load(self):\n        return 1\n\n    def mid(self):\n        a = 0\n        b = 0\n        return a\n\n"
     "    def save(self):\n        return 2\n", "S.load()", "S.save()", ("return 1", "return 10"), ("return 2", "return 20")),
    ("package.json", '{\n  "name": "x",\n\n\n\n\n  "version": "1"\n}\n', "package.json#name", "package.json#version", ('"x"', '"y"'), ('"1"', '"2"')),
]


@pytest.mark.parametrize("then", ["nothing", "ack", "compact"])
@pytest.mark.parametrize("path, code, a, b, change_a, change_b", TWO_IN_ONE)
def test_each_branch_names_something_else_in_one_file(repo, path, code, a, b, change_a, change_b, then):
    (repo / path).write_text(code)
    _note(repo, "N.md", PAD)
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, f"{V}/N.md", "Five.", f"Five is `{a}`.")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, f"{V}/N.md", "# N.md", f"# N\n\nIt has `{b}`.")
    _commit(repo)
    if subprocess.run(["git", "merge", "-q", "side", "-m", "m"], capture_output=True).returncode:  # both in drift.lock
        assert cli.main(["ack"]) == 0
        _git(repo, "commit", "-qm", "m", "--no-verify")
    if then != "nothing":
        assert cli.main([then]) == 0
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "x", "--no-verify", "--allow-empty")
    for change in (change_a, change_b):
        _sub(repo, path, *change)
        _commit(repo, blocked=True)
        _git(repo, "checkout", "HEAD", "--", path)
    if then == "nothing":  # a name that is no longer in the text asks nothing
        assert _verify() == 0
        _sub(repo, f"{V}/N.md", f"`{a}`", "gone")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "past the gate", "--no-verify")
        _sub(repo, path, *change_a)
        _commit(repo)


@pytest.mark.parametrize("path, code, a, b, change_a, change_b", TWO_IN_ONE)
def test_each_branch_acks_something_else_in_one_file(repo, path, code, a, b, change_a, change_b, capsys):
    """Both acked the same text, so together they have seen all of the code as it is after the merge."""
    (repo / path).write_text(code)
    _note(repo, "N.md", f"`{a}` and `{b}` are here.")
    _commit(repo)
    for branch, change in (("side", change_a), ("main", change_b)):
        _git(repo, "checkout", "-q", *(["-b"] if branch == "side" else []), branch)
        _sub(repo, path, *change)
        _ack(repo, "N.md")
        _commit(repo)
    subprocess.run(["git", "merge", "-q", "side", "-m", "m"], capture_output=True)  # a conflict in drift.lock
    capsys.readouterr()
    assert _verify() == 2 and "`asbuilt ack` keeps the bindings of both sides" in capsys.readouterr().err
    assert cli.main(["ack"]) == 0 and "kept the records of both branches in drift.lock" in capsys.readouterr().out
    assert "N.md" not in [r.note for r in af_verify(repo) if r.state in (ck.CHANGED, ck.BROKEN)]
    _git(repo, "commit", "-qm", "m")
    assert _verify() == 0


def test_a_note_is_waiting_by_the_stamp_that_the_check_takes(repo, capsys):
    """After a merge its two stamps have other hashes of the same code. One question was answered by the hashes that fit the code, and the
    other by the newest stamp's."""
    _note(repo, "N.md", "`foo()` and `bar()` are here.")
    _commit(repo)
    for branch, change in (("side", ("return x", "return x + 1")), ("main", ("return y", "return y + 1"))):
        _git(repo, "checkout", "-q", *(["-b"] if branch == "side" else []), branch)
        _sub(repo, "src/pkg/a.py", *change)
        for note in ("A.md" if branch == "side" else "B.md", "N.md"):
            _ack(repo, note)
        _commit(repo)
    _merge(repo)

    def asked():
        records = RecordStore.at(repo, V)
        code = CodeView(records.ws)
        r = ck.check(repo, V, "N.md", records=records, code=code)
        assert len(records.stamps.for_note("N.md")) == 2 and records.standing("N.md") != records.standing("N.md", code) == r.stamp
        assert records.previous("N.md", r.stamp.note_hash, code) == r.stamp
        return r.state, ck.was_waiting(records, "N.md", code)
    assert asked() == (ck.FRESH, False)
    _sub(repo, "src/pkg/a.py", "return y + 1", "return y + 2")
    _git(repo, "commit", "-qam", "past the gate", "--no-verify")
    assert asked() == (ck.CHANGED, True)


def af_verify(r):
    from asbuilt import audit
    return audit.verify(r, V)


@pytest.mark.parametrize("style", ["merge", "diff3"])
def test_a_lock_conflict_that_shares_lines(repo, style):
    """git puts only what differs between its markers: two bindings of one note share the `doc` line."""
    _git(repo, "config", "merge.conflictStyle", style)
    (repo / "src/pkg/b.py").write_text("def beam():\n    return 1\n")
    _note(repo, "0.md", PAD)
    _commit(repo)
    for branch, old, new in (("side", "Five.", "Five `foo()`."), ("main", "One.", "One `beam()`.")):
        _git(repo, "checkout", "-q", *(["-b"] if branch == "side" else []), branch)
        _sub(repo, f"{V}/0.md", old, new)
        _commit(repo)
    subprocess.run(["git", "merge", "-q", "side", "-m", "m"], capture_output=True)
    assert "<<<<<<<" in (repo / "drift.lock").read_text()
    before = {k for ref in ("main", "side") for k in drift_io.parse_lock(gitx.blob_at(repo, ref, "drift.lock"))}
    assert cli.main(["ack"]) == 0 and drift_io.lock(repo).keys() == before


SIDES = {
    # what git says → (doc, target) → sig, of both sides
    "two notes bound to the same code": ("""
<<<<<<< HEAD
doc = "N2.md"
=======
doc = "N3.md"
>>>>>>> side
target = "a.py#f"
sig = "11"
""", {("N2.md", "a.py#f"): "11", ("N3.md", "a.py#f"): "11"}),
    "a note more on one side": ("""doc = "N1.md"
<<<<<<< HEAD
target = "b.py#late"
sig = "22"

[[bindings]]
doc = "N2.md"
target = "b.py#late"
sig = "22"
||||||| 1234567
<<<<<<<<< of what they started from
target = "x"
=========
target = "y"
>>>>>>>>> that
=======
target = "b.py#early"
sig = "33"
>>>>>>> side
""", {("N1.md", "b.py#late"): "22", ("N2.md", "b.py#late"): "22", ("N1.md", "b.py#early"): "33"}),
    "one binding, two sigs": ("""doc = "N1.md"
target = "gone.py"
<<<<<<< HEAD
sig = "44"
=======
sig = "55"
>>>>>>> side
""", {("N1.md", "gone.py"): "44"}),
    "only the markers taken out": ("""doc = "N1.md"
target = "gone.py"
sig = "44"
sig = "55"
""", {("N1.md", "gone.py"): "44"}),
}


@pytest.mark.unit
@pytest.mark.parametrize("what", SIDES)
def test_a_binding_goes_to_the_note_it_had(tmp_path, what):
    """git leaves out of a conflict what both sides have, before it and after it. Read as one list of lines, a side's binding went to the
    other side's note, or was lost."""
    text, bindings = SIDES[what]
    first = {("A.md", "a.py"): "00"}
    out = drift_io.joined(tmp_path, f'version = 1\n\n[[bindings]]\n{gitx.lock_block("A.md", "a.py", "00")}\n\n[[bindings]]\n{text}')
    assert drift_io.parse_lock(out) == first | bindings and drift_io.joined(tmp_path, out) is None
    assert drift_io.joined(tmp_path, text + "something = else\n") is None


def test_two_branches_bind_another_note_to_the_same_code(repo):
    for branch, name in (("side", "M3.md"), ("main", "M2.md")):
        _git(repo, "checkout", "-q", *(["-b"] if branch == "side" else []), branch)
        _note(repo, name, "Uses `foo()`.")
        _commit(repo)
    subprocess.run(["git", "merge", "-q", "side", "-m", "m"], capture_output=True)
    assert "<<<<<<<" in (repo / "drift.lock").read_text()
    assert cli.main(["ack"]) == 0
    assert {d for d, _ in drift_io.lock(repo)} == {f"{V}/{n}" for n in ("A.md", "B.md", "M2.md", "M3.md")}


@pytest.mark.parametrize("style", ["merge", "diff3"])
def test_a_conflict_about_names_that_toml_writes_otherwise(repo, style, capsys):
    """The names were taken as TOML writes them: no file was found under them, so the code couldn't say which side fits, and each
    name came out with one more backslash."""
    _git(repo, "config", "merge.conflictStyle", style)
    note, code = 'Café "x" \\y.md', 'src/pkg/we"ird\\é.py'
    odd = f"{V}/{note}", f"{code}#odd"
    (repo / code).write_text("def odd():\n    return 1\n")
    _note(repo, note, "Uses `odd()`.")
    _commit(repo)
    sigs = {}
    for branch in ("side", "main"):
        _git(repo, "checkout", "-q", *(["-b"] if branch == "side" else []), branch)
        (repo / code).write_text(f"def odd():\n    return '{branch}'\n")
        _git(repo, "add", "-A")
        assert cli.main(["ack", note, "-m", branch]) == 0
        _commit(repo)
        sigs[branch] = drift_io.lock(repo)[odd]
    before = drift_io.lock(repo).keys()
    subprocess.run(["git", "merge", "-q", "side", "-m", "m"], capture_output=True)
    assert "<<<<<<<" in (repo / "drift.lock").read_text()
    _git(repo, "checkout", "--theirs", "--", code)
    _git(repo, "add", code)
    capsys.readouterr()
    cli.main(["ack"])
    assert "kept the records of both branches" in capsys.readouterr().out
    lock = drift_io.lock(repo)
    assert lock.keys() == before and sigs["main"] != sigs["side"] == lock[odd]
    assert _state(repo, note).state == ck.FRESH


@pytest.mark.parametrize("n", [3, 4])
def test_many_branches_and_a_lock_settled_for_one(repo, n):
    for i in range(n):
        (repo / f"src/pkg/m{i}.py").write_text(f"def fn{i}():\n    return {i}\n")
    _note(repo, "N.md", "\n\n\n".join(f"Part {i}.\n\nText." for i in range(n)))
    _commit(repo)
    for i in range(n):
        _git(repo, "checkout", "-qb", f"b{i}", "main")
        _sub(repo, f"{V}/N.md", f"Part {i}.", f"Part {i} is `fn{i}()`.")
        _commit(repo)
    _git(repo, "checkout", "-q", "main")
    for i in range(n):
        if subprocess.run(["git", "merge", "-q", f"b{i}", "-m", "m"], capture_output=True).returncode:
            _git(repo, "checkout", "--ours", "drift.lock")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-qm", "m", "--no-verify")
    assert len(drift_io.lock(repo).keys() & {(f"{V}/N.md", f"src/pkg/m{i}.py#fn{i}") for i in range(n)}) < n
    for i in range(n):
        _sub(repo, f"src/pkg/m{i}.py", f"return {i}", f"return {i} + 1")
        _commit(repo, blocked=True)
        _git(repo, "checkout", "HEAD", "--", f"src/pkg/m{i}.py")


def test_many_branches_that_ack_and_one_that_edits(repo):
    n = 4
    for i in range(n):
        (repo / f"src/pkg/m{i}.py").write_text(f"def fn{i}():\n    return {i}\n")
    _note(repo, "N.md", "Top.\n\n" + "\n\n".join(f"`fn{i}()` is {i}." for i in range(n)))
    _commit(repo)
    for i in range(n):
        _git(repo, "checkout", "-qb", f"b{i}", "main")
        _sub(repo, f"src/pkg/m{i}.py", f"return {i}", f"return {i} + 0")
        if i:
            _ack(repo, "N.md")
        else:
            _sub(repo, f"{V}/N.md", "Top.", "Top, edited.")
        _commit(repo)
    _git(repo, "checkout", "-q", "main")
    for i in range(n):
        _merge(repo, f"b{i}")
    assert len(st.load(repo / V).for_note("N.md")) == n and _state(repo, "N.md").state == ck.FRESH


@pytest.mark.unit
def test_each_of_many_merged_branches_speaks_for_a_text_that_none_of_them_had():
    stamps = [st.Stamp("N.md", h, {f"{h}.py": st.Binding(h)}, {}, [], f"2026-01-0{i}T00:00:00Z", "t", "update") for i, h in enumerate("abcd", 1)]
    assert st.vouched(stamps, "d", {}, "N.md")[0].bindings.keys() == {"d.py"}
    assert st.vouched(stamps, "none", {}, "N.md")[0].bindings.keys() == {"a.py", "b.py", "c.py", "d.py"}


# --- what a merge brings, and no gate sees ---

@pytest.mark.parametrize("history", ["merge", "squash", "shallow"])
def test_a_second_definition_comes_with_the_merge(repo, history, tmp_path):
    (repo / "src/pkg/d.py").write_text("def twice():\n    return 1\n\n\ndef other():\n    return 0\n")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _note(repo, "N.md", "`twice()` returns 1.")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "src/pkg/d.py", "return 0\n", "return 0\n\n\ndef twice():\n    return 2\n")
    _commit(repo)
    if history == "squash":
        _git(repo, "merge", "-q", "--squash", "side")
        _git(repo, "commit", "-qm", "m", "--no-verify")
        _git(repo, "branch", "-D", "side")
    else:
        _merge(repo)
    if history == "shallow":
        _git(repo, "clone", "-q", "--depth", "1", f"file://{repo}", str(tmp_path / "c"))
        repo = tmp_path / "c"
    assert _state(repo, "N.md").state == ck.CHANGED


def test_the_first_edit_after_a_merge_says_what_it_settles(repo, capsys):
    (repo / "src/pkg/conf.py").write_text("TIMEOUT = 3\n")
    _note(repo, "N.md", f"Text.\n\n{PAD}")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, f"{V}/N.md", "Five.", "Five: `TIMEOUT` is 3.")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "src/pkg/conf.py", "3", "4")
    _commit(repo)
    _merge(repo)
    _sub(repo, f"{V}/N.md", "Text.", "The text.")
    capsys.readouterr()
    _commit(repo)
    assert "N.md was waiting on src/pkg/conf.py#TIMEOUT" in capsys.readouterr().out
    _sub(repo, f"{V}/N.md", "The text.", "Text.")
    _commit(repo)
    assert "was waiting" not in capsys.readouterr().out


def test_a_squash_says_what_it_settles(repo, capsys):
    (repo / ".asbuilt/config.json").write_text(f'{{"vault": "{V}", "gate": "branch"}}\n')
    _note(repo, "N.md", f"Uses `foo()`.\n\n{PAD}")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, f"{V}/N.md", "Five.", "Five, on side.")
    _commit(repo)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _ack(repo, "A.md")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, f"{V}/N.md", "# N.md", "# N, on main")
    _commit(repo)
    subprocess.run(["git", "merge", "-q", "--squash", "side"], capture_output=True)
    capsys.readouterr()
    _commit(repo)
    assert "N.md was waiting on src/pkg/a.py#foo" in capsys.readouterr().out and not gitx.merging(repo)


def test_one_branch_renames_the_note_and_the_other_edits_it(repo, capsys):
    (repo / "src/pkg/b.py").write_text("def beam():\n    return 1\n")
    _note(repo, "N.md", f"Uses `foo()`.\n\n{PAD}")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _git(repo, "mv", f"{V}/N.md", f"{V}/Renamed.md")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, f"{V}/N.md", "Five.", "Five `beam()`.")
    _commit(repo)
    _merge(repo)
    assert not (repo / V / "N.md").exists() and _state(repo, "Renamed.md").state == ck.FRESH
    _sub(repo, "src/pkg/b.py", "return 1", "return 2")
    _commit(repo, blocked=True)
    _ack(repo, "Renamed.md")
    _commit(repo)
    assert st.load(repo / V, as_written=True).for_note("N.md") == [] and {d for d, _ in drift_io.lock(repo) if "N.md" in d} == set()
    assert "src/pkg/b.py#beam" in st.load(repo / V).latest("Renamed.md").bindings and _verify() == 0


# --- where code is that a merge brought together with a note, and that is gone from its file

BOX = "class Box:\n    size = 1\n\n    def area(self):\n        return 2\n"


@pytest.fixture
def box(repo):
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "N.md", "`Box.area()` counts.")
    _commit(repo)
    _git(repo, "branch", "side")
    return repo


def test_code_that_one_branch_moved_and_an_edit_of_the_other(box):
    """The note has a later stamp, from the branch that moved the code. That one is about the new place, and doesn't make a copy of it."""
    _git(box, "mv", "src/pkg/box.py", "src/pkg/moved.py")
    _commit(box)
    assert st.load(box / V).latest("N.md").bindings.keys() == {"src/pkg/moved.py#Box"}
    _git(box, "checkout", "-q", "side")
    _sub(box, f"{V}/N.md", "counts", "still counts")
    _commit(box)
    _git(box, "checkout", "-q", "main")
    _merge(box)
    r = _state(box, "N.md")
    assert [f.kind for f in r.findings] == ["moved"] and ck.mechanically_benign(r) and _verify() == 0


def test_a_copy_that_was_there_when_a_merge_stamped_the_note(box):
    """The note was edited in the merge itself, which `git log` passes over unless it is told not to."""
    _git(box, "checkout", "-q", "side")
    (box / "src/pkg/copy.py").write_text(BOX)
    _commit(box)
    _git(box, "checkout", "-q", "main")
    _git(box, "commit", "-qm", "x", "--allow-empty")
    _git(box, "merge", "-q", "--no-commit", "--no-ff", "side")
    _sub(box, f"{V}/N.md", "counts", "still counts")
    lock = (box / "drift.lock").read_text()
    _commit(box)
    assert (box / "drift.lock").read_text() == lock and gitx.run(box, "rev-parse", "HEAD^2")
    (box / "src/pkg/box.py").unlink()
    _git(box, "commit", "-qam", "past the gate", "--no-verify")
    assert _state(box, "N.md").state == ck.BROKEN and _verify() == 1


def test_code_that_the_other_branch_brought_and_moved(repo):
    """Only its history says when the note was bound, and there was no copy then."""
    _git(repo, "checkout", "-qb", "side")
    (repo / "src/pkg/box.py").write_text(BOX)
    _note(repo, "N.md", "`Box.area()` counts.")
    _commit(repo)
    _git(repo, "mv", "src/pkg/box.py", "src/pkg/moved.py")
    _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "commit", "-qm", "x", "--allow-empty")
    _git(repo, "merge", "-q", "--no-commit", "--no-ff", "side")
    _commit(repo)
    assert st.load(repo / V).latest("N.md").bindings.keys() == {"src/pkg/moved.py#Box"} and _verify() == 0


def test_a_removed_original_that_one_branch_answered(box):
    """Both copies were there when it was asked, and somebody said that the note is about the other one now. An edit of the note on another
    branch doesn't bring the question back."""
    (box / V / "N.md").write_text((box / V / "N.md").read_text() + "\n".join(f"\nParagraph {i}.\n" for i in range(4)))
    _commit(box)
    _git(box, "branch", "-f", "side")
    (box / "src/pkg/copy.py").write_text(BOX)
    _commit(box)
    (box / "src/pkg/box.py").unlink()
    _commit(box, blocked=True)
    _ack(box, "N.md")
    _commit(box)
    _git(box, "checkout", "-q", "side")
    _sub(box, f"{V}/N.md", "Paragraph 3", "The last paragraph")
    _commit(box)
    _git(box, "checkout", "-q", "main")
    _merge(box)
    assert _verify() == 0 and cli.main(["ack"]) == 0
    assert st.load(box / V).latest("N.md").bindings.keys() == {"src/pkg/copy.py#Box"}


@pytest.mark.parametrize("later", ["main", "side"])
def test_a_copy_that_one_branch_saw_and_an_edit_of_the_other(box, later, monkeypatch, capsys):
    """Whichever edited the note last: the other's stamp is about both copies all the same."""
    lines = (box / V / "N.md").read_text() + "\n".join(f"\nParagraph {i}.\n" for i in range(4))
    (box / V / "N.md").write_text(lines)
    _commit(box)
    _git(box, "branch", "-f", "side")
    when = iter(["2027-01-01T00:00:00Z", "2027-01-02T00:00:00Z"][::1 if later == "main" else -1])
    _git(box, "checkout", "-q", "side")
    (box / "src/pkg/copy.py").write_text(BOX)
    _commit(box)
    _sub(box, f"{V}/N.md", "counts", "still counts")
    monkeypatch.setenv("GIT_COMMITTER_DATE", next(when))
    _commit(box)
    (box / "src/pkg/box.py").unlink()
    _git(box, "commit", "-qam", "past the gate", "--no-verify")
    _git(box, "checkout", "-q", "main")
    _sub(box, f"{V}/N.md", "Paragraph 3", "The last paragraph")
    monkeypatch.setenv("GIT_COMMITTER_DATE", next(when))
    _commit(box)
    _git(box, "checkout", "-q", "side")
    _merge(box, "main")
    assert gitx.run(box, "rev-parse", "HEAD^2") and _verify() == 1 and "BROKEN   N.md" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["clean", "stopped", "squashed"])
def test_a_copy_that_only_the_other_branch_saw(box, how, capsys):
    """There the note is broken. The last commit of the branch that gets it has the code in its place still, and no copy: the gate acked
    a merge that waited to be committed, and said nothing."""
    _git(box, "checkout", "-q", "side")
    (box / "src/pkg/copy.py").write_text(BOX)
    _commit(box)
    _sub(box, f"{V}/N.md", "counts", "still counts")
    _commit(box)
    (box / "src/pkg/box.py").unlink()
    _git(box, "commit", "-qam", "past the gate", "--no-verify")
    assert _verify() == 1
    _git(box, "checkout", "-q", "main")
    _git(box, "commit", "-qm", "x", "--allow-empty")
    _git(box, "merge", "-q", *{"clean": ("--no-ff", "-m", "m"), "stopped": ("--no-ff", "--no-commit"), "squashed": ("--squash",)}[how], "side")
    if how != "clean":
        capsys.readouterr()
        _commit(box, blocked=True)
        assert '"N" is BROKEN' in capsys.readouterr().out
    assert _state(box, "N.md").state == ck.BROKEN and _verify() == 1
    if how == "stopped":
        _git(box, "commit", "-qm", "m", "--no-verify")
        assert _verify() == 1
