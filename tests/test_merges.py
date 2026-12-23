"""What a merge, a rebase, a squash, a shallow clone or a `git commit <path>` does to the records: a real
change must stay a change, and what either branch bound must stay bound."""

import os
import shutil
import subprocess
import sys

import pytest

from livedocs import check as ck, cli, config, drift_io, gitx, stamp as stp, stamps as st
from livedocs.hooks import pre_commit
from test_records import STAMPS, V, _ack, _commit, _git, _state, _sub, _verify, repo  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(shutil.which("drift") is None, reason="drift is not installed")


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
    hook.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m livedocs.cli hook pre-commit\n')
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


def test_a_blocked_commit_leaves_no_records_behind(repo):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _note(repo, "N.md", "Uses `foo()`.")
    before = (repo / STAMPS).read_bytes(), (repo / "drift.lock").read_bytes()
    _commit(repo, blocked=True)
    assert before == ((repo / STAMPS).read_bytes(), (repo / "drift.lock").read_bytes())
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
    note.write_text("---\nlivedocs: snapshot\n---\n# N\n\nUses `foo()`.\n")
    _commit(repo)
    note.write_text("---\ntype: x\n---\n# N\n\nUses `foo()`.\n")
    assert _state(repo, "N.md").state == ck.UNKNOWN
    _commit(repo)
    assert _state(repo, "N.md").state == ck.FRESH
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    assert _state(repo, "N.md").state == ck.CHANGED


def test_a_rename_vouches_for_nothing(repo):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "commit", "-qam", "skipped the gate")
    (repo / V / "Sub").mkdir()
    _git(repo, "mv", f"{V}/A.md", f"{V}/Sub/A.md")
    _git(repo, "mv", f"{V}/B.md", f"{V}/Sub/B.md")
    _commit(repo)
    assert _verify() == 1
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


def test_a_project_that_moved_on(repo, capsys):
    (repo / ".livedocs").rename(repo / ".asbuilt")
    assert pre_commit.main() == 1 and "uv tool install asbuilt" in capsys.readouterr().out
