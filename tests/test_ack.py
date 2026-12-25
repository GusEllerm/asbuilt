"""`asbuilt ack` (P45) and the gate that asks once per branch (P46)."""

import json
import subprocess
from dataclasses import replace

import pytest

from asbuilt import ack, checker as ck, cli, drift_io, gitx, planner, stamps as st, symbols as sy
from asbuilt.hooks import pre_commit
from asbuilt.workspace import Workspace
from _helpers import STAMPS, V, _commit, _git, _note, _state, _sub, _targets, _verify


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
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "read it"]) == 0  # nor does a person's word cover what can't be compared
    assert _bound(half_read) == was and "src/small.ts can't be parsed, so this doesn't cover `src/small.ts` (line 3)" in capsys.readouterr().out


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
    """The edit says nothing about that name, and the other file's is other code. Until 0.6.1 it was taken for it."""
    (repo / "src/pkg/g.py").write_text("def gauge(x):\n    return x * 3\n")
    _note(repo, "Uses `gauge()`.")
    _commit(repo)
    was = _bound(repo, "src/pkg/g.py#gauge")
    (repo / "src/pkg/g.py").write_text("def f(:\n    pass\n")
    (repo / "src/pkg/other.py").write_text("def gauge(z):\n    return 1\n")
    _sub(repo, f"{V}/N.md", "Uses", "Now it uses")
    capsys.readouterr()
    _commit(repo, blocked=True)
    assert "src/pkg/g.py#gauge: no longer found" in capsys.readouterr().out and _bound(repo, "src/pkg/g.py#gauge") == was
    _sub(repo, f"{V}/N.md", "`gauge()`", "`src/pkg/other.py#gauge`")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/other.py#gauge"}


WALK = "def walk(x):\n    return x * 3\n"
WALK_TS = "export function walk(x) {\n  return x * 3;\n}\n"
DOG = "class Dog:\n    def walk(self):\n        return 3\n"
CANT = "\n\ndef f(:\n    pass\n"
# file → the code it had, a version of it that doesn't parse, of which drift has a fingerprint, and that version put right
UNREADABLE = {"src/walk.py": (WALK, WALK.replace("3", "4") + CANT, WALK.replace("3", "4")),  # by itself, `walk` is the name of this file as well
              "src/g.py": (WALK, WALK.replace("3", "4") + CANT, WALK.replace("3", "4")),
              "src/walk.ts": (WALK_TS, WALK_TS.replace("* 3", "* "), WALK_TS.replace("3", "4"))}


def _unreadable(repo, path, others=0, text="Uses `walk()`, and `foo()`."):
    """A note bound to `path#walk`, which changes then, in a file that doesn't parse any more. `others`: files that get a `walk` of their own."""
    (repo / path).write_text(UNREADABLE[path][0])
    _note(repo, text)
    _commit(repo)
    was = _bound(repo, f"{path}#walk")
    assert all(was)
    (repo / path).write_text(UNREADABLE[path][1])
    for i in range(others):
        (repo / f"src/other{i}{path[path.index('.'):]}").write_text({"py": "def walk(z):\n    return 1\n", "ts": "export function walk(z) {\n  return 1;\n}\n"}[path[-2:]])
        _git(repo, "add", "-A")  # names are looked up in what git has
    return was


def _asks_once_it_can_be_read(repo, path, capsys):
    """As the code was, the note is right about it. As it is now, somebody has to look."""
    good, _, changed = UNREADABLE[path]
    _git(repo, "commit", "-qam", "whatever is left", "--allow-empty", "--no-verify")
    capsys.readouterr()
    assert _verify() == 0 and f"not checked, because {path} can't be parsed: N.md" in capsys.readouterr().out
    (repo / path).write_text(good)
    assert _verify() == 0 and "can't be parsed" not in capsys.readouterr().out
    (repo / path).write_text(changed)
    assert _verify() == 1
    capsys.readouterr()
    _commit(repo, blocked=True)
    out = capsys.readouterr().out
    assert '"N" is CHANGED' in out and f"{path}#walk" in out


@pytest.mark.parametrize("others", [0, 1, 2])
@pytest.mark.parametrize("how", ["ack -m", "ack", "edit", "stamp"])
@pytest.mark.parametrize("path", UNREADABLE)
def test_a_file_that_cannot_be_read_costs_the_note_nothing(repo, path, how, others, capsys):
    """Its names stay bound as they were when somebody last read the note, by both records. Until 0.6.1 they were bound to nothing or to another
    file, or to the file as it is, and then nothing asked about a change that was made meanwhile."""
    was = _unreadable(repo, path, others)
    if how == "ack -m":
        assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    elif how == "ack":
        _sub(repo, "src/pkg/a.py", "# c1", "# c2")
        _settle(repo, "ack")
    else:
        _sub(repo, f"{V}/N.md", "Uses", "It uses")
        assert how == "edit" or cli.main(["stamp", "N.md"]) == 0
    out = capsys.readouterr()
    _commit(repo)
    said = out.out + out.err + capsys.readouterr().out
    assert _targets(repo) == {f"{path}#walk", "src/pkg/a.py#foo"} and _bound(repo, f"{path}#walk") == was
    assert f"{path} can't be parsed" in said and not any(x in said for x in ("is gone", "from here on", "several files"))
    _asks_once_it_can_be_read(repo, path, capsys)


def test_what_an_ack_says_of_a_file_that_cannot_be_read(repo, capsys):
    """That it doesn't cover it. "Nothing to ack, the last stamp covers this code" was not so."""
    was = _unreadable(repo, "src/walk.py")
    cant = "N.md: src/walk.py can't be parsed, so this doesn't cover `walk()` (line 3)."
    before = (repo / STAMPS).read_text()
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    out = capsys.readouterr().out
    assert cant in out and out.endswith("\nnothing acked: N.md\n") and "covers" not in out and (repo / STAMPS).read_text() == before
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    foo = _bound(repo, "src/pkg/a.py#foo")
    assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    out = capsys.readouterr().out
    assert cant in out and "acked and staged: N.md\nthat covers src/pkg/a.py as it is here" in out and "nothing acked" not in out
    assert _bound(repo, "src/walk.py#walk") == was and _bound(repo, "src/pkg/a.py#foo")[0] != foo[0]
    _sub(repo, f"{V}/N.md", "Uses", "It uses")
    assert cli.main(["stamp", "N.md"]) == 0 and cant in capsys.readouterr().err


@pytest.mark.parametrize("others", [0, 1])
@pytest.mark.parametrize("now", ["`walk(x)`", "`walk`", "`src/walk.py#walk`"])
def test_an_edit_that_writes_a_name_otherwise_while_its_file_cannot_be_read(repo, now, others, capsys):
    """With its path, for example, as asbuilt says to. The note lost the name to that, and nothing said so."""
    was = _unreadable(repo, "src/walk.py", others)
    _sub(repo, f"{V}/N.md", "`walk()`", now)
    _commit(repo)
    assert _bound(repo, "src/walk.py#walk") == was and _last(repo, "N.md").mentions["src/walk.py#walk"] == [[now.strip("`"), 3]]
    assert _targets(repo) == {"src/walk.py#walk", "src/pkg/a.py#foo"}
    _asks_once_it_can_be_read(repo, "src/walk.py", capsys)


@pytest.mark.parametrize("before, now, bound", [
    ("`walk()`", "`src/other0.py#walk`", {"src/other0.py#walk"}), ("`walk()` in `src/walk.py`", "`walk()` in `src/other0.py`", {"src/other0.py#walk"}),
    ("`walk()`", "Nothing", set()), ("`walk()`", "`walker()`", set()), ("`walk()`", "`Dog.walk()`", {"src/dog.py#Dog"})])
def test_an_edit_that_is_about_something_else_while_a_file_cannot_be_read(repo, before, now, bound):
    """Then the note doesn't name that code any more, whether it can be read or not."""
    (repo / "src/dog.py").write_text(DOG)
    _unreadable(repo, "src/walk.py", 1, text=f"{before}, and `foo()`.")
    _sub(repo, f"{V}/N.md", before, now)
    _commit(repo)
    assert _targets(repo) == {"src/pkg/a.py#foo", *bound} and _verify() == 0


@pytest.mark.parametrize("name, code, top, cut", [("walk()", WALK, "walk", ("(x)", "(x")), ("Dog.walk()", DOG, "Dog", ("class", "X = [1, 2\n\nclass"))])
def test_an_ack_of_code_that_drift_does_not_find_in_a_file_that_cannot_be_read(repo, name, code, top, cut, capsys):
    """The gate asks about it, and another file has what it was. But the name is still in the file, so it may be there, and changed."""
    (repo / "src/walk.py").write_text(code)
    _note(repo, f"Uses `{name}`.")
    _commit(repo)
    was = _bound(repo, f"src/walk.py#{top}")
    (repo / "src/walk.py").write_text(code.replace(*cut).replace("3", "4"))
    (repo / "src/copy.py").write_text(code)
    _commit(repo, blocked=True)
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    assert "nothing acked: N.md" in capsys.readouterr().out and _bound(repo, f"src/walk.py#{top}") == was
    _commit(repo, blocked=True)
    (repo / "src/walk.py").write_text(code.replace("3", "4"))
    capsys.readouterr()
    _commit(repo, blocked=True)
    assert '"N" is CHANGED' in capsys.readouterr().out


@pytest.mark.parametrize("path, copies", [("src/walk.py", 0), ("src/walk.py", 1), ("src/walk.py", 2), ("src/g.py", 0)])
@pytest.mark.parametrize("how", ["ack -m", "edit"])
def test_a_name_that_is_nowhere_in_a_file_that_cannot_be_read(repo, how, path, copies, capsys):
    """If one other file has that very code, it went there. If none has or two have, nothing says where it is."""
    (repo / path).write_text(WALK)
    _note(repo, "Uses `walk()`.")
    _commit(repo)
    was = _bound(repo, f"{path}#walk")
    (repo / path).write_text(CANT)
    for i in range(copies):
        (repo / f"src/copy{i}.py").write_text(WALK)
    _git(repo, "add", "-A")
    if how == "edit":
        _sub(repo, f"{V}/N.md", "Uses", "It uses")
    else:
        assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    _commit(repo, blocked=copies != 1)
    assert _targets(repo) == {"src/copy0.py#walk" if copies == 1 else f"{path}#walk"} and (copies == 1 or _bound(repo, f"{path}#walk") == was)
    assert ("means the one in src/copy0.py from here on" in capsys.readouterr().out) == (copies == 1)


def test_a_member_that_an_edit_adds_while_its_class_cannot_be_read(repo):
    """Of a TypeScript file that doesn't parse, some names can be read all the same. They are no reason to vouch for the rest."""
    box = "export class Box {\n  area() {\n    return 3;\n  }\n\n  lid() {\n    return 2;\n  }\n}\n"
    (repo / "src/box.ts").write_text(box)
    _note(repo, "`Box.area` counts.")
    _commit(repo)
    sig, was = _bound(repo, "src/box.ts#Box")
    (repo / "src/box.ts").write_text(box.replace("3", "4") + "export function f( {\n")
    _sub(repo, f"{V}/N.md", "counts", "and `Box.lid` count")
    _commit(repo)
    assert _bound(repo, "src/box.ts#Box") == (sig, replace(was, qualnames=["Box.lid", "Box.area"]))
    (repo / "src/box.ts").write_text(box.replace("3", "4"))
    _commit(repo, blocked=True)


def test_a_member_that_an_edit_names_instead_while_its_class_cannot_be_read(repo):
    """Only that one counts from then on, and against what it was when the file could be read."""
    box = "export class Box {\n  area() {\n    return 3;\n  }\n\n  lid() {\n    return 2;\n  }\n}\n"
    (repo / "src/box.ts").write_text(box)
    _note(repo, "`Box.area` counts.")
    _commit(repo)
    sig, was = _bound(repo, "src/box.ts#Box")
    (repo / "src/box.ts").write_text(box.replace("2", "5") + "export function f( {\n")
    _sub(repo, f"{V}/N.md", "Box.area", "Box.lid")
    _commit(repo)
    assert _bound(repo, "src/box.ts#Box") == (sig, replace(was, qualnames=["Box.lid"]))
    (repo / "src/box.ts").write_text(box.replace("2", "5"))
    _commit(repo, blocked=True)


@pytest.mark.parametrize("copies", [0, 1, 2])
def test_a_name_beside_a_method_of_that_name_while_no_file_can_be_read(repo, copies):
    """It meant the method, a function of its own, or one of two. So it does now: what could have been two isn't the method."""
    files = {"src/dog.py": DOG, **{f"src/copy{i}.py": WALK for i in range(copies)}}
    for path, code in files.items():
        (repo / path).write_text(code)
    _note(repo, "Uses `Dog.walk()` and `walk()`.")
    _commit(repo)
    was = _last(repo, "N.md")
    assert set(was.bindings) == {"src/dog.py#Dog", *(["src/copy0.py#walk"] if copies == 1 else [])}
    for path, code in files.items():
        (repo / path).write_text(code + CANT)
    _sub(repo, f"{V}/N.md", "Uses", "It uses")
    _commit(repo)
    now = _last(repo, "N.md")
    assert (now.bindings, now.mentions) == (was.bindings, was.mentions) and now.unresolved == (["walk()"] if copies == 2 else [])


def test_a_word_that_waits_beside_a_name_whose_file_cannot_be_read(repo, capsys):
    """Code came after the note, and an ack bound the call to it but not the word. An ack of the broken file doesn't either."""
    _note(repo, "Uses `walk()`, `walk()` again and a `walk`.")
    _commit(repo)
    (repo / "src/walk.py").write_text(WALK)
    _git(repo, "add", "-A")
    assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    was = _last(repo, "N.md")
    assert was.unresolved == ["walk"] and set(was.bindings) == {"src/walk.py#walk"}
    (repo / "src/walk.py").write_text(WALK + CANT)
    _git(repo, "add", "-A")
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    assert "doesn't cover `walk()` (line 3). That" in capsys.readouterr().out
    now = _last(repo, "N.md")
    assert (now.bindings, now.mentions, now.unresolved) == (was.bindings, was.mentions, was.unresolved)


def test_a_binding_that_only_the_stamp_has_while_its_file_cannot_be_read(repo, capsys):
    """A merge conflict in drift.lock was settled for the side without it. What the stamp says is enough to ask."""
    was = _unreadable(repo, "src/walk.py")
    drift_io.unlink(repo, f"{V}/N.md", "src/walk.py#walk")
    assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    _commit(repo)
    assert _bound(repo, "src/walk.py#walk") == (None, was[1])
    _asks_once_it_can_be_read(repo, "src/walk.py", capsys)


@pytest.mark.parametrize("how", ["ack -m", "edit"])
@pytest.mark.parametrize("name, said, good, cut", [
    ("package.json", "scripts.build", '{"scripts": {"build": "a"}}\n', '{"scripts": {"build": "a"\n'), ("rates.json", "rates.json#speed", '{"speed": "a"}\n', '{"speed": "a"\n'),
    ("rates.toml", "rates.toml#speed", 'speed = "a"\n', 'speed = "a"\nx = \n')])
def test_a_key_that_another_file_has_too_while_its_own_cannot_be_read(repo, name, said, good, cut, how):
    """The gate asks as soon as such a file changes, so a person can answer for it. But the key stays what it was, in the file where it was."""
    (repo / f"src/{name}").write_text(good)
    _note(repo, f"See `{said}`.")
    _commit(repo)
    members = _bound(repo, f"src/{name}")[1].members
    (repo / f"src/{name}").write_text(cut.replace('"a"', '"b"'))
    (repo / f"src/pkg/{name}").write_text(good.replace('"a"', '"c"'))
    if how == "edit":
        _sub(repo, f"{V}/N.md", "See", "Look at")
    else:
        _commit(repo, blocked=True)
        assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    _commit(repo)
    assert _targets(repo) == {f"src/{name}"} and _bound(repo, f"src/{name}")[1].members == members
    (repo / f"src/{name}").write_text(good.replace('"a"', '"b"'))
    assert _verify() == 1
    _commit(repo, blocked=True)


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
    p = planner.plan(Workspace.at(repo, V), "N.md", text, sy.index_worktree(repo), was, ack=True)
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
