"""`asbuilt ack` (P45) and the gate that asks once per branch (P46)."""

import json
import subprocess
from dataclasses import replace

import pytest

from asbuilt import ack, checker as ck, cli, drift_io, gitx, planner, stamps as st, symbols as sy
from asbuilt.hooks import pre_commit
from asbuilt.workspace import Workspace
from _helpers import STAMPS, V, _commit, _git, _note, _state, _sub, _verify


def _staged(r):
    return set(gitx.changed_files(r, cached=True))


def _last(r, note):
    return st.load(r / V).latest(note)


@pytest.mark.unit
def test_each_reason_covers_the_notes_before_it():
    args = ack.argv(["A.md", "Design/B c.md", "-m", "one", "--by", "me", "C.md", "--reason", "two", "--", "-odd.md"])
    assert args == ["--note=A.md", "--note=Design/B c.md", "-m", "one", "--by", "me", "--note=C.md", "--reason", "two", "--note=-odd.md"]
    steps = [("note", "a"), ("note", "b"), ("why", "x"), ("note", "c"), ("why", "y")]
    assert ack.groups(steps) == [(["a", "b"], "x"), (["c"], "y")]


@pytest.mark.parametrize("args", [["A.md"], ["-m", "why"], ["A.md", "-m", "<why>"], ["A.md", "-m", " "], ["A.md", "-m", "x", "B.md"], ["Nope.md", "-m", "x"]])
def test_an_ack_says_which_note_and_why(repo, args, capsys):
    before = (repo / V / ".asbuilt/stamps.jsonl").read_text()
    assert cli.main(["ack", *args]) == 2 and "asbuilt ack:" in capsys.readouterr().err
    assert (repo / V / ".asbuilt/stamps.jsonl").read_text() == before


def test_one_command_after_a_blocked_commit(repo, capsys):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    _commit(repo, blocked=True)
    assert 'asbuilt ack A.md B.md -m "<why>"' in capsys.readouterr().out
    assert cli.main(["ack", "A.md", "-m", "still adds nothing", "docs/vault/B.md", "-m", "other"]) == 0
    assert capsys.readouterr().out == "acked and staged: A.md, B.md\n"
    assert (_last(repo, "A.md").reason, _last(repo, "B.md").reason) == ("still adds nothing", "other")
    assert pre_commit.main() == 0  # nothing left to `git add`
    _git(repo, "commit", "-qm", "x")
    assert _verify() == 0 and not gitx.changed_files(repo)
    assert cli.main(["ack", "A.md", "docs/vault/A.md", "-m", "again"]) == 0  # one note
    assert capsys.readouterr().out.endswith("\nnothing to ack, the last stamp covers this code: A.md\n")
    assert not _staged(repo)


def test_an_ack_covers_the_staged_code_if_any_is_staged(repo):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "-A")
    _sub(repo, "src/pkg/a.py", "return x + 1", "return x + 2")
    assert cli.main(["ack", "A.md", "-m", "fine"]) == 0
    assert pre_commit.main() == 0
    _git(repo, "commit", "-qm", "x")
    _commit(repo, blocked=True)  # the second change was never looked at


def test_an_ack_with_nothing_staged_covers_the_files_here(repo):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    assert cli.main(["ack", "A.md", "-m", "fine"]) == 0
    assert _staged(repo) == {"drift.lock", f"{V}/.asbuilt/stamps.jsonl"}
    _commit(repo)


def test_an_ack_keeps_one_that_was_not_staged(repo):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    assert cli.main(["stamp", "B.md", "--ack", "--reason", "by hand"]) == 0
    _git(repo, "add", "src")
    assert cli.main(["ack", "A.md", "-m", "fine"]) == 0
    assert _last(repo, "B.md").reason == "by hand" and pre_commit.main() == 0


def test_without_notes_it_acks_the_harmless_and_lists_the_rest(repo, capsys):
    _sub(repo, "src/pkg/a.py", "# c1", "# another comment")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    assert cli.main(["ack"]) == 1
    out = capsys.readouterr().out
    assert "nothing they say changed: A.md" in out and 'asbuilt ack B.md -m "<why>"' in out
    assert _last(repo, "A.md").reason == "mechanical: comment-only" or _last(repo, "A.md").reason.startswith("mechanical: ")
    assert cli.main(["ack", "B.md", "-m", "fine"]) == 0
    assert cli.main(["ack"]) == 0 and "every note is reconciled" in capsys.readouterr().out


def test_an_ack_stays_when_other_notes_still_wait_and_the_gates_stamps_do_not(repo, capsys):
    """Both make records in a copy of what is staged. The commit that passes makes the gate's again; nobody would make the ack again."""
    _sub(repo, "src/pkg/a.py", "# c1", "# another comment")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    (repo / V / "N.md").write_text("# N\n\nUses `foo()`.\n")
    _git(repo, "add", "-A")
    before = (repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes()
    assert pre_commit.main() == 1 and 'asbuilt ack B.md -m "<why>"' in capsys.readouterr().out
    assert before == ((repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes()) and STAMPS not in _staged(repo)
    assert cli.main(["ack"]) == 1  # B needs somebody
    assert _last(repo, "A.md").reason.startswith("mechanical: ") and STAMPS in _staged(repo) and not gitx.unstaged_files(repo)
    assert cli.main(["ack", "B.md", "-m", "fine"]) == 0
    _commit(repo)
    assert st.load(repo / V).notes() == ["A.md", "B.md", "N.md"] and _verify() == 0


def test_a_note_that_was_never_stamped_is_not_called_reconciled(repo, capsys):
    (repo / V / "New.md").write_text("# New\n\n`foo()`\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    capsys.readouterr()
    assert cli.main(["ack"]) == 0
    out = capsys.readouterr().out
    assert "1 note was committed without the gate" in out and "`asbuilt stamp --all`" in out and "every note" not in out


def test_check_names_what_changed_for_a_note_edited_past_the_gate(repo, capsys):
    """`ack` lists the note, and says that `check` shows what changed: it showed only that the note was edited."""
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    with (repo / V / "B.md").open("a") as f:
        f.write("\nMore.\n")
    assert cli.main(["check", "B.md"]) == 1 and "edited" in capsys.readouterr().out  # the commit is going to ask
    _git(repo, "commit", "-qam", "past the gate", "--no-verify")
    assert cli.main(["ack"]) == 1 and "B.md" in capsys.readouterr().out
    assert cli.main(["check", "B.md"]) == 1
    out = capsys.readouterr().out
    assert "is CHANGED" in out and "src/pkg/a.py" in out


def test_ack_says_which_notes_still_have_a_merge_conflict(repo, capsys):
    _git(repo, "checkout", "-qb", "side")
    for branch, line in (("side", "One."), ("main", "Two.")):
        _git(repo, "checkout", "-q", branch)
        with (repo / V / "A.md").open("a") as f:
            f.write(f"\n{line}\n")
        _git(repo, "commit", "-qam", line, "--no-verify")
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "side"], capture_output=True)
    capsys.readouterr()
    assert cli.main(["ack"]) == 1
    out = capsys.readouterr().out
    assert f"its merge conflict isn't settled: {V}/A.md" in out and "every note" not in out


# --- once per branch

@pytest.fixture
def per_branch(repo):
    assert cli.main(["init", "--vault", V, "--no-claude", "--gate", "branch"]) == 0
    assert json.loads((repo / ".asbuilt/config.json").read_text())["gate"] == "branch"
    _git(repo, "config", "core.hooksPath", "/dev/null")  # these tests call the gate themselves
    _commit(repo)
    _git(repo, "checkout", "-qb", "feature")
    return repo


def test_a_branch_is_asked_once(per_branch, capsys):
    repo = per_branch
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo)
    out = capsys.readouterr().out
    assert "1 note to reconcile before this branch merges" in out and "A.md" in out
    _sub(repo, "src/pkg/a.py", "return x + 1", "return x + 2")
    _commit(repo)
    assert _verify() == 1  # CI stops the merge
    capsys.readouterr()
    assert cli.main(["ack"]) == 1 and "CHANGED  A.md" in capsys.readouterr().out
    assert cli.main(["ack", "A.md", "-m", "fine"]) == 0
    _commit(repo)
    assert _verify() == 0


def test_when_to_ask_is_what_the_commit_says(per_branch, capsys):
    """Not the file here, when that has an edit which isn't staged."""
    cfg = per_branch / ".asbuilt/config.json"
    _sub(per_branch, "src/pkg/a.py", "return x", "return x + 1")
    _git(per_branch, "add", "-A")
    branch, commit = cfg.read_text(), cfg.read_text().replace('"branch"', '"commit"')
    assert branch != commit
    for staged, here, rc in ((branch, commit, 0), (commit, branch, 1)):
        cfg.write_text(staged)
        _git(per_branch, "add", cfg.as_posix())
        cfg.write_text(here)
        assert pre_commit.main() == rc
    capsys.readouterr()


def test_a_branch_still_stamps_the_notes_it_edits(per_branch):
    _sub(per_branch, "src/pkg/a.py", "return x", "return x + 1")
    _sub(per_branch, f"{V}/A.md", "Uses", "Now uses")
    _commit(per_branch)
    assert _state(per_branch).state == ck.FRESH


@pytest.mark.parametrize("where", [("checkout", "-q", "main"), ("checkout", "-q", "--detach")])
def test_the_default_branch_and_no_branch_ask_at_every_commit(per_branch, where):
    _git(per_branch, *where)
    _sub(per_branch, "src/pkg/a.py", "return x", "return x + 1")
    _commit(per_branch, blocked=True)


def test_the_remote_says_which_branch_is_the_default(per_branch):
    _git(per_branch, "update-ref", "refs/remotes/origin/feature", "HEAD")
    _git(per_branch, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/feature")
    assert gitx.default_branches(per_branch) == {"feature"}
    _sub(per_branch, "src/pkg/a.py", "return x", "return x + 1")
    _commit(per_branch, blocked=True)


def test_an_unknown_gate_setting_blocks(per_branch, capsys):
    _sub(per_branch, ".asbuilt/config.json", '"branch"', '"brnch"')
    _sub(per_branch, "src/pkg/a.py", "return x", "return x + 1")
    _commit(per_branch, blocked=True)
    assert "brnch" in capsys.readouterr().out


def test_an_edit_on_a_branch_says_which_waiting_change_it_settles(per_branch, capsys):
    _sub(per_branch, "src/pkg/a.py", "return x", "return x + 1")
    _commit(per_branch)
    _sub(per_branch, "docs/vault/A.md", "Uses", "It uses")
    capsys.readouterr()
    _commit(per_branch)
    assert "A.md was waiting on src/pkg/a.py#foo" in capsys.readouterr().out and _verify() == 0


def test_a_note_with_an_unstaged_edit_is_not_acked(repo, capsys):
    _sub(repo, "docs/vault/A.md", "Uses", "Never uses")
    (repo / V / "New.md").write_text("# New\n\nUses `foo()`.\n")
    for note in ("A.md", "New.md"):
        assert cli.main(["ack", note, "-m", "x"]) == 2 and f"{note} has an edit that isn't staged" in capsys.readouterr().err


def test_an_ack_says_which_code_it_does_not_cover(repo, capsys):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    assert cli.main(["ack", "A.md", "-m", "x"]) == 0 and "`git add` it to the same commit" in capsys.readouterr().out
    _git(repo, "reset", "-q", "--hard")
    (repo / "src/pkg/b.py").write_text("def new():\n    return 1\n")
    (repo / V / "New.md").write_text("# New\n\nUses `new()`.\n")
    _commit(repo)
    _sub(repo, "src/pkg/b.py", "1", "2  # c")
    _git(repo, "add", "-A")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")  # what `git commit -a` would add
    assert cli.main(["ack", "A.md", "-m", "x"]) == 1 and "src/pkg/a.py has changes that aren't staged" in capsys.readouterr().out


@pytest.mark.parametrize("file", ["drift.lock", "docs/vault/.asbuilt/stamps.jsonl"])
def test_records_with_conflict_markers_are_an_error_with_a_way_out(repo, file, capsys):
    was = (repo / file).read_text()
    (repo / file).write_text("<<<<<<< HEAD\n" + was + "=======\n>>>>>>> feat\n")
    for command in (["verify"], ["affected"]):
        assert cli.main(command) == 2 and "`asbuilt ack` keeps" in capsys.readouterr().err
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1 and "`asbuilt ack` keeps" in capsys.readouterr().out
    assert cli.main(["ack"]) == 0 and f"kept the records of both branches in {file}" in capsys.readouterr().out
    assert [l for l in (repo / file).read_text().splitlines() if l] == [l for l in was.splitlines() if l]
    assert cli.main(["verify"]) == 0 and pre_commit.main() == 0


def test_a_drift_lock_that_is_broken_otherwise_stays(repo, capsys):
    (repo / "drift.lock").write_text("no table at all\n")
    assert cli.main(["ack"]) == 2 and "drift.lock can't be read" in capsys.readouterr().err
    assert (repo / "drift.lock").read_text() == "no table at all\n"


def test_init_says_that_asking_per_branch_needs_ci(repo, capsys):
    assert cli.main(["init", "--vault", V, "--gate", "branch"]) == 0 and "make it required" in capsys.readouterr().out
    assert cli.main(["init", "--vault", V, "--gate", "commit"]) == 0 and "make it required" not in capsys.readouterr().out


def test_a_bare_ack_names_the_files_that_it_cannot_read(repo, capsys):
    """Nothing in those was compared, so the notes about them are not known to be right."""
    (repo / "src/pkg/b.py").write_text("def new():\n    return 1\n")
    (repo / "src/pkg/c.py").write_text("def newer():\n    return 1\n")
    (repo / V / "New.md").write_text("# New\n\nUses `new()`, `newer()` and `foo()`.\n")
    _commit(repo)
    capsys.readouterr()
    assert cli.main(["ack"]) == 0 and capsys.readouterr().out == "every note is reconciled with the code\n"
    before = (repo / STAMPS).read_text()
    _sub(repo, "src/pkg/a.py", "def bar", "def bar(")
    _sub(repo, "src/pkg/b.py", "def new", "def new(")
    _sub(repo, "src/pkg/c.py", "def newer", "def newer(")
    assert cli.main(["ack"]) == 0 and _verify() == 0
    said = "not checked, because src/pkg/a.py, src/pkg/b.py, src/pkg/c.py can't be parsed: A.md, B.md, New.md"
    out = capsys.readouterr().out
    assert out.startswith(said + "\nasbuilt verify: ") and out.count(said) == 2 and "reconciled" not in out
    _sub(repo, "src/pkg/a.py", "def bar(", "def bar")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    assert cli.main(["ack"]) == 1
    out = capsys.readouterr().out
    assert "not checked, because src/pkg/b.py, src/pkg/c.py can't be parsed: New.md\n" in out and "2 notes need you" in out
    assert (repo / STAMPS).read_text() == before


# --- a file that can't be read here, beside something that `ack` or the gate would settle by itself

@pytest.fixture
def half_read(repo):
    """A note about all of a TypeScript module, and two functions in Python. Then an edit of the module that doesn't parse."""
    (repo / "src/small.ts").write_text("export const X = 1;\n\nexport function small() {\n  return X;\n}\n")
    _note(repo, "All of `src/small.ts`, and `foo()`, and in the end `later()`.")
    _commit(repo)
    assert set(st.load(repo / V).latest("N.md").bindings) == {"src/small.ts", "src/pkg/a.py#foo"}
    _sub(repo, "src/small.ts", "return X;", "return X +;")
    return repo


def _bound(repo, target="src/small.ts"):
    """What the note was last checked against, by both records."""
    return drift_io.lock(repo).get((f"{V}/N.md", target)), st.load(repo / V).latest("N.md").bindings.get(target)


def _settle(repo, how):
    """By whoever does it without a person: a bare `ack`, after the change got past the gate, or the gate itself."""
    _git(repo, "add", "-A")
    if how == "ack":
        _git(repo, "commit", "-qm", "past the gate", "--no-verify")
        assert cli.main(["ack"]) == 0
    else:
        _commit(repo)


@pytest.mark.parametrize("how", ["ack", "gate"])
def test_a_harmless_change_beside_a_file_that_cannot_be_read(half_read, how, capsys):
    """The ack of the one covered the other, and from then on nothing asked about that."""
    was = _bound(half_read), _bound(half_read, "src/pkg/a.py#foo")
    _sub(half_read, "src/pkg/a.py", "# c1", "# c2")
    capsys.readouterr()
    _settle(half_read, how)
    out = capsys.readouterr().out
    assert "src/small.ts can't be parsed: N.md" in out and "N.md" not in "".join(l for l in out.splitlines() if "acked" in l)
    assert (_bound(half_read), _bound(half_read, "src/pkg/a.py#foo")) == was
    assert _verify() == 0 and "src/small.ts can't be parsed: N.md" in capsys.readouterr().out
    _sub(half_read, "src/small.ts", "return X +;", "return X + 1;")
    _commit(half_read, blocked=True)
    assert '"N" is CHANGED' in capsys.readouterr().out


def test_an_edit_past_the_gate_beside_a_file_that_cannot_be_read(half_read, capsys):
    was, before = _bound(half_read), (half_read / STAMPS).read_text()
    _sub(half_read, f"{V}/N.md", "All of", "The whole of")
    capsys.readouterr()
    _settle(half_read, "ack")
    out = capsys.readouterr().out
    assert "not checked, because src/small.ts can't be parsed: N.md" in out and "stamped and staged" not in out
    assert _bound(half_read) == was and (half_read / STAMPS).read_text() == before
    assert _verify() == 0
    out = capsys.readouterr().out
    assert "src/small.ts can't be parsed: N.md" in out and "the commit that contains the edit" not in out and "no stamp is about" not in out
    (half_read / "src/pkg/new.py").write_text("def later():\n    return 1\n")  # and what it waited for is no reason to vouch for it either
    _settle(half_read, "gate")
    assert _bound(half_read) == was and (half_read / STAMPS).read_text() == before


@pytest.mark.parametrize("how", ["ack", "gate"])
def test_a_name_that_arrives_beside_a_file_that_cannot_be_read(half_read, how, capsys):
    """The name is bound, and the file stays bound as it was when somebody last read the note."""
    was = _bound(half_read)
    (half_read / "src/pkg/new.py").write_text("def later():\n    return 1\n")
    _settle(half_read, how)
    assert _bound(half_read, "src/pkg/new.py#later")[1] and _bound(half_read) == was
    assert st.load(half_read / V).latest("N.md").mentions["src/small.ts"] == [["src/small.ts", 3]]
    assert cli.main(["ack", "N.md", "-m", "read it"]) == 0  # which a person can change
    assert _bound(half_read)[0] != was[0]


@pytest.mark.parametrize("others", [1, 2])
@pytest.mark.parametrize("how", ["ack", "gate"])
def test_a_name_that_arrives_and_one_that_only_other_files_have_now(repo, how, others, capsys):
    """The file with `gauge()` can't be read. What has the name elsewhere is other code, which the note was never about."""
    code = "def gauge(x):\n    return x * 3\n"
    (repo / "src/pkg/g.py").write_text(code)
    _note(repo, "Uses `gauge()`, and in the end `later()`.")
    _commit(repo)
    was = _bound(repo, "src/pkg/g.py#gauge")
    (repo / "src/pkg/g.py").write_text(code.replace("3", "4") + "\n\ndef f(:\n    pass\n")
    for i in range(others):
        (repo / f"src/pkg/other{i}.py").write_text(f"def gauge(z):\n    return {i}\n")
    _commit(repo)
    (repo / "src/pkg/new.py").write_text("def later():\n    return 1\n")
    capsys.readouterr()
    _settle(repo, how)
    out = capsys.readouterr().out
    assert "N.md (`later()`)" in out and "src/pkg/g.py can't be parsed: N.md" in out and "from here on" not in out and "several files" not in out
    assert was[1] and _bound(repo, "src/pkg/g.py#gauge") == was
    assert st.load(repo / V).latest("N.md").bindings.keys() == {"src/pkg/g.py#gauge", "src/pkg/new.py#later"}
    (repo / "src/pkg/g.py").write_text(code.replace("3", "4"))
    _commit(repo, blocked=True)
    assert '"N" is CHANGED' in capsys.readouterr().out


def test_an_edit_and_a_name_that_only_another_file_has_now(repo, capsys):
    """The edit is a person's, who is told what it does."""
    (repo / "src/pkg/g.py").write_text("def gauge(x):\n    return x * 3\n")
    _note(repo, "Uses `gauge()`.")
    _commit(repo)
    (repo / "src/pkg/g.py").write_text("def f(:\n    pass\n")
    (repo / "src/pkg/other.py").write_text("def gauge(z):\n    return 1\n")
    _sub(repo, f"{V}/N.md", "Uses", "Now it uses")
    capsys.readouterr()
    _commit(repo)
    assert "`gauge()` (line 3) means the one in src/pkg/other.py from here on" in capsys.readouterr().out


def test_an_old_stamp_with_one_name_in_two_files_of_which_one_cannot_be_read(repo):
    """Until 0.4 a name was bound in every file that has it. The one that can be read is no reason to drop the other."""
    for name in ("g", "h"):
        (repo / f"src/pkg/{name}.py").write_text("def gauge(x):\n    return x * 3\n")
    _note(repo, "Uses `src/pkg/g.py#gauge`.")
    _commit(repo)
    was = st.load(repo / V).latest("N.md")
    text, (b,) = "# N\n\nUses `gauge()`.\n", was.bindings.values()
    both = {f"src/pkg/{name}.py#gauge": b for name in ("g", "h")}
    was = replace(was, bindings=both, mentions={t: [["gauge()", 3]] for t in both})
    _sub(repo, "src/pkg/g.py", "x * 3", "x *")
    p = planner.plan(Workspace.at(repo, V), "N.md", text, sy.index_worktree(repo), was, ack=True, unseen=True)
    assert p.raws == was.mentions and p.carried == {"src/pkg/g.py#gauge": b} and not p.unresolved


SMALL = "export const X = 1;\n\nexport function small() {\n  return X;\n}\n"
CARD = "function Inner() {\n  return 1;\n}\n\nexport default Inner;\n"
CLASS = "class Crate:\n    size = 1\n\n    def area(self):\n        return 2\n\n    def lid(self):\n        return 3\n"


@pytest.mark.parametrize("before, after, change", [
    ("`Crate.area()` counts", "`Crate.area(self)` counts", "area"), ("`Crate.area()` counts", "`Crate.area` counts", "area"),
    ("`Crate.area()` counts", "`src/pkg/crate.py#Crate.area` counts", "area"), ("`Crate.area()` counts", "`crate.area()` counts", "area"),
    ("`Crate` and `Crate.area()`", "`Crate` and `Crate.area`", "area"), ("`Crate.lid()` and `Crate.area()`", "`Crate.lid()` and `Crate.area`", "area"),
    ("`Crate.area()` counts", "`Crate.area` counts", "gone"), ("All of `src/small.ts`", "All of `small.ts`", "file"),
    ("`<Card />` counts", "`Card` counts", "card")])  # which is `Inner` in its file
def test_a_name_that_an_edit_past_the_gate_wrote_otherwise(repo, before, after, change, capsys):
    """It was as good as gone from the note, so its code could change, and `ack` stamped the note."""
    (repo / "src/pkg/crate.py").write_text(CLASS)
    (repo / "src/small.ts").write_text(SMALL)
    (repo / "src/Card.tsx").write_text(CARD)
    _note(repo, f"{before}.")
    _commit(repo)
    _sub(repo, f"{V}/N.md", before, after)
    _git(repo, "commit", "-qam", "past the gate", "--no-verify")
    assert _state(repo, "N.md").reasons == [ck.EDITED] and ck.classify_report(_state(repo, "N.md")) is ck.ReportDisposition.UNCOVERED
    if change == "gone":
        (repo / "src/pkg/crate.py").unlink()
    else:
        _sub(repo, *{"area": ("src/pkg/crate.py", "return 2", "return 4"), "file": ("src/small.ts", "return X", "return X + 1"),
                     "card": ("src/Card.tsx", "return 1", "return 2")}[change])
    capsys.readouterr()
    _commit(repo, blocked=True)
    assert f'"N" is {"BROKEN" if change == "gone" else "CHANGED"}' in capsys.readouterr().out
    _git(repo, "commit", "-qm", "past the gate", "--no-verify")
    stamps = (repo / STAMPS).read_text()
    assert _verify() == 1 and cli.main(["ack"]) == 1 and (repo / STAMPS).read_text() == stamps


@pytest.mark.parametrize("after", ["Nothing here", "`Case.area()` counts", "`json.area()` counts", "`foo()` counts", "`Tank.lid()` and `src/pkg/a.py`"])
def test_a_name_that_an_edit_past_the_gate_took_out(repo, after):
    """Its code can change. The others were there before, or have none of its names."""
    (repo / "src/pkg/crate.py").write_text(CLASS)
    (repo / "src/pkg/case.py").write_text(CLASS.replace("Crate", "Case"))
    _note(repo, "`foo()`, `Case.area()` and `json.area()` count, not `Crate.area()`.")
    _commit(repo)
    _note(repo, f"{after}.")
    _git(repo, "commit", "-qam", "past the gate", "--no-verify")
    _sub(repo, "src/pkg/crate.py", "return 2", "return 4")
    _commit(repo)
    assert _verify() == 0 and cli.main(["ack"]) == 0


CFG = '{"scripts": {"test": "a", "lint": "b"}}\n'


@pytest.mark.parametrize("before, after, code", [
    ("`Crate.area()`", "`Crate.surface()`", CLASS.replace("area", "surface")), ("`Crate.area()`", "`Crate`", CLASS.replace("area", "surface")),
    ("`Crate.area()`", "`Case.area()`", CLASS.replace("area", "surface")), ("`cfg.json#scripts.test`", "`cfg.json#scripts.lint`", None),
    ("`cfg.json#scripts.test`", "`other.json#scripts.test`", None), ("`src/pkg/crate.py#Crate.area`", "`src/pkg/crate.py`", CLASS.replace("area", "surface"))])
def test_a_note_and_its_code_that_were_put_right_together_past_the_gate(repo, before, after, code):
    """By somebody without the hook. The note is about something else now, so what it named before is no question."""
    (repo / "src/pkg/crate.py").write_text(CLASS)
    (repo / "src/pkg/case.py").write_text(CLASS.replace("Crate", "Case"))
    (repo / "cfg.json").write_text(CFG)
    (repo / "other.json").write_text(CFG)
    _note(repo, f"See {before}.")
    _commit(repo)
    (repo / "src/pkg/crate.py").write_text(code or CLASS)
    _sub(repo, "cfg.json", '"a"', '"c"')
    _sub(repo, f"{V}/N.md", before, after)
    _git(repo, "commit", "-qam", "past the gate", "--no-verify")
    assert _verify() == 0 and ck.classify_report(_state(repo, "N.md")) is ck.ReportDisposition.UNCOVERED


def test_code_that_moved_out_of_a_file_that_cannot_be_read(repo, capsys):
    """Nothing says that it did, so the gate asks. Whoever says that the note is right has answered."""
    code = "def gauge(x):\n    return x * 3\n"
    (repo / "src/pkg/g.py").write_text(code)
    _note(repo, "Uses `gauge()`.")
    _commit(repo)
    (repo / "src/pkg/g.py").write_text("def f(:\n    pass\n")
    (repo / "src/pkg/moved.py").write_text(code)
    _commit(repo, blocked=True)
    assert cli.main(["ack", "N.md", "-m", "it moved"]) == 0
    _commit(repo)
    assert st.load(repo / V).latest("N.md").bindings.keys() == {"src/pkg/moved.py#gauge"} and _verify() == 0


def test_code_that_drift_leaves_out_is_not_acked_with_the_rest(repo, monkeypatch, capsys):
    """Nothing says whether that changed, so `ack` and `rebind` leave the note, and `verify` says why."""
    _note(repo, "Uses `foo()` and `bar()`, and in the end `later()`.")
    _commit(repo)
    before, real = (repo / STAMPS).read_text(), drift_io.check_json

    def without_bar(*a, **kw):
        found = real(*a, **kw)
        for d in found["docs"]:
            if d["path"] == f"{V}/N.md":
                d["anchors"] = [x for x in d["anchors"] if not x["identity"].endswith("#bar")]
        return found
    monkeypatch.setattr(drift_io, "check_json", without_bar)
    _sub(repo, "src/pkg/a.py", "# c1", "# c2")
    (repo / "src/pkg/new.py").write_text("def later():\n    return 1\n")
    _git(repo, "add", "-A")
    why = "drift.lock binds code for it that drift says nothing about: N.md"
    assert _verify() == 0 and why in capsys.readouterr().out
    assert cli.main(["rebind"]) == 0 and "(`asbuilt check <note>`): N.md" in capsys.readouterr().out
    assert cli.main(["ack"]) == 0
    assert [l for l in (repo / STAMPS).read_text().splitlines() if '"N.md"' in l] == [l for l in before.splitlines() if '"N.md"' in l]
