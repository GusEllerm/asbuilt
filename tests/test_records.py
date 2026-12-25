"""The records (stamps and drift.lock) under everything git and parallel agents do to them: a note must
never stop being checked without a word. Each test is a way it did, found in review or in an adopter."""

import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from asbuilt import arrivals, audit as au, checker as ck, cli, config, drift_io, githook, gitx, hooks, install, moves, staged, stamp as stp, stamps as st, workspace, writer
from asbuilt.coverage import coverage
from asbuilt.hooks import pre_commit, read_gate, stop_heads_up
from asbuilt.workspace import RecordStore, SnapshotSession, Workspace
from _helpers import STAMPS, V, _ack, _commit, _git, _note, _state, _sub, _verify, clone


def test_an_ack_whose_lock_is_not_staged_is_refused(repo, capsys):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _ack(repo, "A.md")
    _commit(repo, "src", "docs", blocked=True)
    out = capsys.readouterr().out
    assert "drift.lock changed since it was staged" in out and f"git add drift.lock {STAMPS}" in out
    _commit(repo)
    assert _verify() == 0


def test_a_commit_that_touches_nothing_bound_ignores_unstaged_records(repo):
    _ack(repo, "A.md")
    (repo / "other.txt").write_text("x")
    _commit(repo, "other.txt")


def test_the_gate_starts_no_process_for_each_file(repo, monkeypatch):
    """Found in review: a commit of 3,000 files took half a minute."""
    from asbuilt import gitx
    for i in range(60):
        (repo / f"img{i}.txt").write_text("x")
    _git(repo, "add", "-A")
    runs, real = [], subprocess.run
    monkeypatch.setattr(gitx.subprocess, "run", lambda *a, **kw: runs.append(a) or real(*a, **kw))
    assert pre_commit.main() == 0 and len(runs) < 20


def test_a_file_that_is_missing_reads_as_missing_whatever_its_name(repo):
    from asbuilt import gitx
    assert gitx.blob_at(repo, "HEAD", "docs/[v]ault/none.md") is None and gitx.blob_bytes(repo, "HEAD", "docs/[v]ault/none.md") is None
    assert gitx.blob_at(repo, "HEAD", "docs") is None and gitx.blob_at(repo, "", "docs/vault/A.md").startswith("# A")


def test_parallel_acks_all_count(repo):
    notes = [f"N{i}.md" for i in range(6)]
    for n in notes:
        (repo / "docs/vault" / n).write_text(f"# {n}\n\nUses `foo()` and `bar()`.\n")
    _commit(repo)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    ps = [subprocess.Popen([sys.executable, "-m", "asbuilt.cli", "stamp", n, "--ack", "--reason", "fine"], stdout=subprocess.DEVNULL)
          for n in ["A.md", *notes]]
    assert [p.wait() for p in ps] == [0] * 7
    assert [_state(repo, n).state for n in ["A.md", *notes]] == [ck.FRESH] * 7
    assert not [p for p in (repo / "docs/vault/.asbuilt").iterdir() if p.name.startswith("stamps.jsonl") and p.name != "stamps.jsonl"]


def test_a_merge_of_an_edited_note_and_an_auto_ack_keeps_the_note_checked(repo):
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, "docs/vault/A.md", "Uses", "Always uses")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "src/pkg/a.py", "# c1", "# another comment")
    _commit(repo)  # acked by the gate
    _git(repo, "merge", "-q", "side", "-m", "m")
    assert _state(repo).state == ck.FRESH and _verify() == 0  # each binding from the branch that agrees with the lock
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo, blocked=True)
    _git(repo, "commit", "-qm", "skipped the gate")
    assert _verify() == 1


def test_a_merge_of_two_acks_of_one_note_needs_no_third(repo):
    (repo / "docs/vault/A.md").write_text("# A\n\nUses `foo()` and `bar()`.\n")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    _ack(repo, "A.md"); _ack(repo, "B.md")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _ack(repo, "A.md")
    _commit(repo)
    subprocess.run(["git", "merge", "-q", "side", "-m", "m"], check=True, env=os.environ | {
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    assert _state(repo).state == ck.FRESH and _verify() == 0
    assert stp.compact(repo, "docs/vault") == (3, 2)  # A's two halves become one stamp
    assert _state(repo).state == ck.FRESH


def test_a_merge_of_two_edits_of_one_note_keeps_it_checked(repo, capsys):
    note = repo / "docs/vault/A.md"
    note.write_text("# A\n\nUses `foo()`.\n\n1\n\n2\n\n3\n\nEnd.\n")
    _commit(repo)
    _git(repo, "checkout", "-qb", "side")
    _sub(repo, "docs/vault/A.md", "Uses", "Always uses")
    _commit(repo)
    _git(repo, "checkout", "-q", "main")
    _sub(repo, "docs/vault/A.md", "End.", "The end.")
    _commit(repo)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q", "side", "-m", "m"], check=True)
    assert _state(repo).reasons == [ck.EDITED] and _verify() == 0  # nothing it names has changed
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    capsys.readouterr()
    _commit(repo, blocked=True)
    assert "asbuilt ack A.md -m" in capsys.readouterr().out
    assert cli.main(["ack", "A.md", "-m", "both edits hold"]) == 0
    assert st.load(repo / "docs/vault").latest("A.md").verdict == st.UPDATE  # the first stamp of this text
    _commit(repo)
    assert _state(repo).state == ck.FRESH


def test_an_edit_in_progress_is_left_to_its_commit(repo):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _sub(repo, "docs/vault/A.md", "Uses", "Now uses")
    assert _verify() == 0


def test_an_auto_ack_covers_what_is_staged_not_what_is_on_disk(repo):
    _sub(repo, "src/pkg/a.py", "# c1", "# another comment")
    _git(repo, "add", "-A")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    assert pre_commit.main() == 0
    _git(repo, "commit", "-qm", "only the comment")
    _commit(repo, blocked=True)


def test_the_gate_does_not_undo_an_ack_it_was_not_given(repo):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    _ack(repo, "A.md")
    _git(repo, "add", "-A")
    _ack(repo, "B.md")
    assert pre_commit.main() == 1
    assert st.load(repo / "docs/vault").latest("B.md").reason == "still right"


def test_a_check_that_could_not_run_does_not_pass(repo, monkeypatch, capsys):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    with monkeypatch.context() as m:
        m.setattr(drift_io, "check_json", lambda *a, **kw: (_ for _ in ()).throw(drift_io.DriftError("drift check: bad JSON")))
        _commit(repo, blocked=True)
        assert "could not run (drift check: bad JSON)" in capsys.readouterr().out
        assert _verify() == 2
    _git(repo, "reset", "-q", "--hard")
    assert _verify("--vault", "docs/valt") == 2
    lock = (repo / "drift.lock").read_text()
    _git(repo, "rm", "-q", "drift.lock")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo, blocked=True)
    assert "drift.lock is missing" in capsys.readouterr().out and _verify() == 2
    (repo / "drift.lock").write_text(lock)
    (repo / STAMPS).unlink()
    assert _verify() == 2
    (repo / ".asbuilt/config.json").write_text("{")
    _commit(repo, blocked=True)
    assert "not valid JSON" in capsys.readouterr().out and _verify() == 2


@pytest.mark.parametrize("conflict", [False, True], ids=["", "in a conflict"])
@pytest.mark.parametrize("file, was, names_it", [
    (STAMPS, b'"reason":"', "the stamp of A.md in stamps.jsonl is damaged"), (STAMPS, b'"note_hash":"', "the stamp of A.md in stamps.jsonl is damaged"),
    ("drift.lock", b'sig = "', "drift.lock can't be read"), ("drift.lock", b'target = "', "drift.lock can't be read")])
def test_a_byte_in_the_records_that_is_not_utf_8_is_named_and_kept(repo, file, was, names_it, conflict, capsys):
    """`ack` ended with a traceback, because it looks for a merge conflict before it reads them. It still settles one: the next thing to
    do would be to run it, says whatever finds git's markers there."""
    p = repo / file
    bad = p.read_bytes().replace(was, was + b"\xe9", 1)
    assert bad != p.read_bytes()
    p.write_bytes(b"".join([b"<<<<<<< HEAD\n", bad, b"=======\n", bad.replace(b"\xe9", b"\xe9\xe9"), b">>>>>>> other\n"]) if conflict else bad)
    for command in (["ack"], ["ack", "A.md", "-m", "why"], ["verify"]):
        assert cli.main([*command, "--vault", V]) == 2, command
        said = capsys.readouterr().err
        assert names_it in said and "merge conflict" not in said, command
        assert b"\xe9" in p.read_bytes() and b"<<<<" not in p.read_bytes()
    assert conflict or p.read_bytes() == bad


@pytest.mark.unit
@pytest.mark.parametrize("field", ["doc", "target", "sig"])
@pytest.mark.parametrize("value", ["1", "true", "1979-05-27", "[]", "{}"])
def test_a_drift_lock_that_holds_something_else_than_text_is_unreadable(field, value):
    """A number passed for a path, and `verify` ended with a traceback."""
    good = {"doc": '"a.md"', "target": '"x.py#f"', "sig": '"ab"'}
    lines = lambda b: "[[bindings]]\n" + "".join(f"{k} = {v}\n" for k, v in b.items())
    assert drift_io.parse_lock(lines(good)) == {("a.md", "x.py#f"): "ab"}
    with pytest.raises(drift_io.DriftError, match="drift.lock can't be read"):
        drift_io.parse_lock(lines(good) + lines(good | {field: value}))


def test_a_vault_with_nothing_stamped_yet_verifies(repo):
    (repo / "drift.lock").unlink()
    (repo / STAMPS).unlink()
    assert _verify() == 0


def test_names_git_would_quote(repo):
    (repo / "src/pkg/naïve.py").write_text("def plain():\n    return 1\n")
    (repo / "docs/vault/Café \"x\".md").write_text("# C\n\nUses `plain()`.\n")
    _commit(repo)
    assert _state(repo, "Café \"x\".md").state == ck.FRESH
    _sub(repo, "src/pkg/naïve.py", "return 1", "return 2")
    _commit(repo, blocked=True)
    _git(repo, "reset", "-q", "--hard")
    _git(repo, "rm", "-q", "docs/vault/Café \"x\".md")
    _commit(repo)
    assert not [d for d, _ in drift_io.lock(repo) if "Caf" in d]


@pytest.mark.parametrize("spelling", ["docs/vault/", "./docs/vault", "docs//vault", "ABS"])
def test_one_vault_however_it_is_spelled(repo, spelling):
    spelling = str(repo / "docs/vault") if spelling == "ABS" else spelling
    assert cli.main(["init", "--vault", spelling, "--no-claude"]) == 0
    assert config.load(repo).vault == "docs/vault"
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": spelling}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init", "--no-verify")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    assert _verify() == 1
    _commit(repo, blocked=True)


@pytest.mark.parametrize("vault", [".", "..", "/elsewhere"])
def test_a_vault_that_is_not_a_folder_of_the_repository(repo, vault, capsys):
    assert cli.main(["init", "--vault", vault]) == 2
    assert "folder inside the repository" in capsys.readouterr().err


def test_a_linked_note_is_its_own_note(repo):
    (repo / "README.md").write_text("# R\n\nUses `foo()`.\n")
    (repo / "docs/vault/README.md").symlink_to("../../README.md")
    (repo / "docs/vault/Alias.md").symlink_to("B.md")
    assert stp.find_note(repo, "docs/vault", "README.md") == "README.md"
    assert stp.find_note(repo, "docs/vault", "docs/vault/Alias.md") == "Alias.md"


def test_init_makes_the_hook_runnable_again(repo):
    install.install_git(repo)
    hook = repo / ".githooks/pre-commit"
    hook.chmod(0o644)
    w = install.Writer(repo, dry=True)
    install.install_git(repo, w)
    assert "make .githooks/pre-commit executable" in w.log and not os.access(hook, os.X_OK)
    install.install_git(repo)
    assert os.access(hook, os.X_OK)
    hook.write_bytes(githook.PRE_COMMIT.replace("\n", "\r\n").encode())
    install.install_git(repo)
    assert hook.read_bytes() == githook.PRE_COMMIT.encode()


def test_init_leaves_a_merge_rule_and_line_endings_alone(repo):
    ours = repo / "docs/vault/.asbuilt/.gitattributes"
    ours.unlink()
    (repo / ".gitattributes").write_text("**/stamps.jsonl merge=mydriver\n")
    install.install_attributes(repo / "docs/vault/.asbuilt", install.Writer(repo))
    assert not ours.exists()
    (repo / ".gitignore").write_bytes(b"node_modules\r\ndist\r\n")
    w = install.Writer(repo)
    w.write(repo / ".gitignore", w.read(repo / ".gitignore") + "x\n")
    assert (repo / ".gitignore").read_bytes() == b"node_modules\r\ndist\r\nx\n"


def test_an_ack_after_a_merge_goes_by_the_stamp_of_this_text(repo):
    """The other branch's stamp is newer, but of the note as it was: the text here did not change."""
    old = st.load(repo / "docs/vault").latest("A.md")
    _sub(repo, "docs/vault/A.md", "Uses", "Always uses")
    _commit(repo)
    p = repo / STAMPS
    p.write_text(p.read_text() + "\n" + replace(old, stamped="2999-01-01T00:00:00Z").to_json() + "\n")
    _ack(repo, "A.md")


def test_compact_drops_the_bindings_of_deleted_notes(repo):
    (repo / "docs/vault/B.md").unlink()
    assert stp.compact(repo, "docs/vault") == (2, 1)
    assert {d for d, _ in drift_io.lock(repo)} == {"docs/vault/A.md"}


@pytest.mark.unit
def test_a_later_versions_stamp_field_is_ignored():
    line = st.Stamp("a.md", "h", {}, {}, [], "t", "me", st.INITIAL).to_json()
    assert st.Stamp.from_json(line.replace('"by":', '"new_field":1,"by":')).by == "me"


def test_rebind_keeps_who_said_what_about_a_note(repo):
    """An ack that wasn't committed yet had its reason in one place, and `rebind` wrote its own over it. Its `--by` was lost."""
    config = lambda how: (repo / ".asbuilt/config.json").write_text(f'{{"vault": "docs/vault", "path_anchors": {how}}}')
    says = lambda: (s := st.load(repo / V).latest("A.md")).by + ": " + s.reason
    (repo / "src/pkg/big.ts").write_text("export const a = 1;\n")
    (repo / V / "A.md").write_text("# A\n\nUses `foo()`, see `src/pkg/big.ts`.\n")
    _commit(repo)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    assert cli.main(["ack", "A.md", "--by", "me", "-m", "one more is fine"]) == 0
    config('"default-export"')
    assert cli.main(["rebind", "--by", "robot"]) == 0
    assert says() == "me: one more is fine" and len(st.load(repo / V).latest("A.md").bindings) == 1
    _commit(repo)
    config("600")
    assert cli.main(["rebind", "--by", "robot"]) == 0
    assert says().startswith("robot: rebind: asbuilt ") and len(st.load(repo / V).latest("A.md").bindings) == 2


def test_rebind_does_not_vouch_for_a_change_nobody_looked_at(repo, capsys):
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "skipped the gate")
    assert cli.main(["rebind"]) == 0
    assert "1 left as they are" in capsys.readouterr().out and _verify() == 1


# --- one writer at a time


def _together(n, work):
    """Run `work(i)` in n threads that all start at the same moment, and return what each returned."""
    start = threading.Barrier(n)

    def run(i):
        start.wait(timeout=30)
        return work(i)
    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(run, range(n)))


def _stamp(note, sig="ab", stamped="2026-01-01T00:00:00Z"):
    return st.Stamp(note, "sha256:1", {"p.py#T": st.Binding(sig)}, {}, [], stamped, "me", st.INITIAL)


@pytest.mark.unit
def test_threads_that_write_at_once_lose_nothing(tmp_path):
    """A set of locked vaults said to the second thread that the lock was its own, so both wrote and one stamp was gone."""
    _together(8, lambda i: [st.put(tmp_path, _stamp(f"{i}-{k}.md")) for k in range(12)])
    assert st.load(tmp_path).notes() == sorted(f"{i}-{k}.md" for i in range(8) for k in range(12))
    seen = []

    def alone(_):
        with st.writing(tmp_path), st.writing(tmp_path):
            seen.append("in")
            threading.Event().wait(0.002)
            seen.append("out")
    _together(8, alone)
    assert seen == ["in", "out"] * 8 and not st.held(tmp_path) and not st._locks


def test_threads_that_bind_at_once_lose_nothing(repo):
    """24 parallel `drift link`s used to leave 8 bindings."""
    before = {d for d, _ in drift_io.lock(repo)}
    for i in range(8):
        (repo / V / f"T{i}.md").write_text(f"# T{i}\n")

    def bind(i):
        for k in range(4):
            records = RecordStore.at(repo, V)
            records.link(f"T{i}.md", ("src/pkg/a.py#foo", "src/pkg/a.py#bar", "src/pkg/a.py", "docs/vault/A.md")[k])
            records.put(_stamp(f"T{i}-{k}.md"))
    _together(8, bind)
    lock = drift_io.lock(repo)
    assert len(lock) == 2 + 8 * 4 and {d for d, _ in lock} == before | {f"{V}/T{i}.md" for i in range(8)}
    assert st.load(repo / V).notes() == ["A.md", "B.md", *sorted(f"T{i}-{k}.md" for i in range(8) for k in range(4))]


WAITS = """
import sys
from asbuilt import cli
print("ready", flush=True)
sys.stdin.readline()
sys.exit(cli.main(sys.argv[1:]))
"""


def _at_once(repo, *commands):
    """Run asbuilt commands in processes that have everything imported before the first of them starts."""
    ps = [subprocess.Popen([sys.executable, "-c", WAITS, *c], cwd=repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
          for c in commands]
    for p in ps:
        assert p.stdout.readline() == "ready\n"
    for p in ps:
        p.stdin.write("go\n")
        p.stdin.flush()
    out = [p.communicate(timeout=120) for p in ps]
    return [p.returncode for p in ps], out


def test_commands_that_write_at_once_lose_nothing(repo):
    """Until 0.6 `ack` staged, `compact` dropped and `rebind` checked outside the lock."""
    notes = [f"N{i}.md" for i in range(5)]
    for n in notes:
        (repo / V / n).write_text(f"# {n}\n\nUses `foo()` and `bar()`.\n")
    _commit(repo)
    for n in ("Old1.md", "Old2.md"):
        (repo / V / n).write_text(f"# {n}\n\nUses `foo()`.\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    (repo / V / "Gone.md").write_text("# G\n\nUses `bar()`.\n")
    stp.stamp(repo, V, "Gone.md", by="t")
    (repo / V / "Gone.md").unlink()
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    codes, out = _at_once(repo, *(["ack", n, "-m", f"why {n}"] for n in ["A.md", *notes]), ["compact"], ["rebind"], ["stamp", "--all"], ["compact"])
    assert codes == [0] * 10, out
    lock, stamps = drift_io.lock(repo), st.load(repo / V)
    everyone = ["A.md", "B.md", *notes, "Old1.md", "Old2.md"]
    assert stamps.notes() == sorted(everyone) and {d for d, _ in lock} == {f"{V}/{n}" for n in everyone}
    for n in everyone:
        s = stamps.latest(n)
        assert {t: lock[f"{V}/{n}", t] for t in s.bindings} == {t: b.sig for t, b in s.bindings.items()}  # the two files are of one mind
        assert _state(repo, n).state == ck.FRESH, n
    assert [stamps.latest(n).reason for n in ["A.md", *notes]] == [f"why {n}" for n in ["A.md", *notes]]


def test_an_ack_that_comes_while_the_gate_looks_is_not_undone(repo, monkeypatch, capsys):
    """The gate read the records, and only then locked them: an ack in between was staged, and then overwritten by the gate's copy."""
    _note(repo, "Uses `foo()`.")  # to be stamped by the gate
    _git(repo, "add", "-A")
    waited, tries, look = [], [], pre_commit._look

    def meanwhile():
        tries.append(1)
        st.put(repo / V, _stamp("Other.md"))
        waited.append(1)

    def looking(records):
        t = threading.Thread(target=meanwhile)
        t.start()
        t.join(timeout=0.3)
        assert tries and not waited  # it has to wait until the gate is done
        rc = look(records)
        late.append(t)
        return rc
    late = []
    monkeypatch.setattr(pre_commit, "_look", looking)
    assert pre_commit.main() == 0, capsys.readouterr().out
    late[0].join(timeout=30)
    assert st.load(repo / V).notes() == ["A.md", "B.md", "N.md", "Other.md"]


def test_no_record_is_written_without_the_lock(repo, monkeypatch, capsys):
    """Every way to change the records of the checkout or to stage them, by every command that does."""
    writes = []

    def watch(module, name, about):
        real = getattr(module, name)

        def watched(*a, **kw):
            if (what := about(*a)) is not None:
                writes.append((name, what))
                assert st.held(repo / V), f"{name} {what} without the lock"
            return real(*a, **kw)
        monkeypatch.setattr(module, name, watched)
    inside = lambda p: p if (p := Path(p).resolve()).is_relative_to(repo) else None
    watch(writer, "replace_file", lambda p, data: inside(p))
    watch(drift_io, "_run", lambda r, cmd, *a: cmd if cmd != "check" and inside(r) else None)
    watch(gitx, "run", lambda r, cmd, *a: a[-1] if cmd == "add" else None)

    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    assert cli.main(["ack", "A.md", "-m", "fine"]) == 0  # in the checkout
    _git(repo, "add", "-A")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    _git(repo, "add", "-A")
    assert cli.main(["ack", "B.md", "-m", "fine"]) == 0  # in a copy of what is staged
    assert ("_run", "link") in writes and writes[-1] == ("run", STAMPS)
    _git(repo, "mv", f"{V}/A.md", f"{V}/A2.md")
    _note(repo, "Uses `foo()`.")
    n = len(writes)
    _commit(repo)
    assert len(writes) > n and st.load(repo / V).notes() == ["A2.md", "B.md", "N.md"]
    (repo / V / "Old.md").write_text("# O\n\nUses `foo()`.\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    for command in (["stamp", "--all"], ["rebind"], ["compact"]):
        (repo / V / "N.md").unlink(missing_ok=command != ["compact"])
        n = len(writes)
        assert cli.main(command) == 0
        assert len(writes) > n or command == ["rebind"]
        _git(repo, "checkout", "-q", "--", V + "/N.md")
    (repo / V / "Hand.md").write_text("# H\n\nUses `foo()`.\n")
    assert cli.main(["stamp", "Hand.md"]) == 0
    p = repo / STAMPS
    p.write_text("<<<<<<< HEAD\n" + p.read_text() + "=======\n>>>>>>> side\n")
    n = len(writes)
    cli.main(["ack"])
    assert ("run", STAMPS) in writes[n:] and "kept the records of both branches" in capsys.readouterr().out


def test_each_command_is_one_writer_from_its_first_look_to_its_last_write(repo, monkeypatch, capsys):
    """A command that locks twice can lose what it read the first time to another one in between."""
    (repo / V / "Gone.md").write_text("# G\n\nUses `bar()`.\n")
    _commit(repo)
    for name in ("Old1.md", "Old2.md"):
        (repo / V / name).write_text(f"# {name}\n\nUses `foo()`.\n")
    (repo / V / "Gone.md").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    drift_io.link(repo, f"{V}/A.md", "src/pkg/a.py#bar")  # so that `rebind` has something to do
    s = st.load(repo / V).latest("A.md")
    st.put(repo / V, replace(s, bindings={**s.bindings, "src/pkg/a.py#bar": replace(s.bindings["src/pkg/a.py#foo"], sig="0")}))
    here, events = str(st.lock_path(repo / V)), []

    def watch(module, name, event, mine):
        real = getattr(module, name)

        def watched(*a, **kw):
            if mine(a[0]):
                events.append(event)
            return real(*a, **kw)
        monkeypatch.setattr(module, name, watched)
    watch(st, "_flocked", "lock", lambda p: str(p) == here)
    watch(st, "load", "read", lambda v: Path(v).resolve() == repo / V)
    watch(drift_io, "lock", "read", lambda r: Path(r).resolve() == repo)
    watch(arrivals, "notes", "names", lambda r: Path(r).resolve() == repo)
    was = (repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes()
    changes = {"compact": lambda: stp.compact(repo, V), "stamp --all": lambda: stp.stamp_all(repo, V), "rebind": lambda: au.rebind(repo, V, reason="r")}
    for command in ("compact", "stamp --all", "rebind", "ack A.md -m x"):
        for run in filter(None, (changes.get(command), lambda c=command: cli.main(c.split()))):
            for f, text in zip(("drift.lock", STAMPS), was):
                (repo / f).write_bytes(text)
            events.clear()
            assert run() != 2, capsys.readouterr()
            assert events[0] == "lock" and events.count("lock") == 1 and "read" in events, command
            assert command.startswith("ack") or (repo / STAMPS).read_bytes() != was[1], command
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    for change, blocked in (("return x + 1", True), ("return  x", False)):
        _git(repo, "checkout", "-q", "HEAD", "--", "src")
        _sub(repo, "src/pkg/a.py", "return x", change)
        _git(repo, "add", "-A")
        events.clear()
        assert pre_commit.main() == int(blocked)
        # It looks at drift.lock and the stamps before that, too, and what it goes by it reads again.
        assert events.count("lock") == 1 and events[:6] == ["read", "read", "lock", "read", "read", "names"]


@pytest.fixture
def impatient(monkeypatch):
    monkeypatch.setattr(st, "LOCK_WAIT_S", 0.3)


def _elsewhere(what, returns=False):
    """Do it in another thread. Returns what stopped it, or what it returned."""
    with ThreadPoolExecutor(1) as pool:
        done = pool.submit(what)
        return done.result(timeout=30) if returns else done.exception(timeout=30)


def test_one_lock_however_the_checkout_is_reached(repo, tmp_path, impatient, monkeypatch):
    """`/var/…` and `/private/var/…` were two vaults to a process, and it waited a minute for itself."""
    link = tmp_path / "link"
    link.symlink_to(repo)
    ways = [repo / V, link / V, Path(V), f"./{V}/", f"{repo}/docs/../{V}", repo / "docs", repo]  # the lock is the checkout's
    assert {st.lock_path(w) for w in ways} == {repo / ".git/asbuilt-write.lock"}
    for first in ways:
        with st.writing(first):
            for w in ways:
                with st.writing(w):  # again, by another way
                    assert st.held(w) and not _elsewhere(lambda w=w: st.held(w), returns=True)
                assert st.held(first)
            assert isinstance(_elsewhere(lambda: st.put(link / V, _stamp("X.md"))), st.Busy)
    monkeypatch.chdir(repo / "docs")
    assert st.lock_path("vault") == repo / ".git/asbuilt-write.lock" and not st.held("vault")
    assert "X.md" not in st.load(repo / V).notes() and _elsewhere(lambda: st.put(link / V, _stamp("X.md"))) is None


def test_the_lock_is_out_of_sight_and_each_worktree_has_its_own(repo, tmp_path, impatient):
    _ack(repo, "A.md")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "x")
    assert (repo / ".git/asbuilt-write.lock").exists() and not (repo / V / ".asbuilt/cache").exists()
    assert gitx.run(repo, "status", "--porcelain", "--ignored").strip() == ""
    _git(repo, "worktree", "add", "-q", str(tmp_path / "wt"))
    other = tmp_path / "wt" / V
    assert st.lock_path(other).parent == repo / ".git/worktrees/wt"
    with st.writing(repo / V):
        assert not st.held(other) and _elsewhere(lambda: st.put(other, _stamp("X.md"))) is None  # it has its own files
    before = st.lock_path(repo / V)
    (repo / V / ".asbuilt").rename(repo / V / "elsewhere")  # and it stays where it is when they move
    assert st.lock_path(repo / V) == before


@pytest.mark.unit
def test_a_copy_without_git_is_locked_in_its_cache(tmp_path):
    with st.writing(tmp_path):
        assert st.held(tmp_path) and st.lock_path(tmp_path) == tmp_path.resolve() / ".asbuilt/cache/write.lock"
    assert not st.held(tmp_path)


@pytest.mark.unit
def test_asking_about_the_lock_of_a_copy_writes_nothing(tmp_path):
    """`held` made the cache folder, and in a folder that can't be written to it ended in a traceback, as `writing` did."""
    (tmp_path / "v").mkdir()
    assert not st.held(tmp_path / "v") and st.lock_path(tmp_path / "v").name == "write.lock"
    assert not list((tmp_path / "v").iterdir())
    (tmp_path / "v").chmod(0o555)
    try:
        assert not st.held(tmp_path / "v")
        with pytest.raises(st.Busy, match="can't be locked"), st.writing(tmp_path / "v"):
            pass
        assert not list((tmp_path / "v").iterdir())
    finally:
        (tmp_path / "v").chmod(0o755)
    with st.writing(tmp_path / "v"):  # and it is there for whoever takes it
        assert (tmp_path / "v/.asbuilt/cache/.gitignore").read_text() == "*\n"


@contextlib.contextmanager
def _another_writes(repo):
    """Another process has the lock meanwhile."""
    holds = subprocess.Popen([sys.executable, "-c", "import sys\nfrom asbuilt import stamps as st\nwith st.writing(sys.argv[1]):\n"
                              "    print('ready', flush=True)\n    sys.stdin.readline()", str(repo / V)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holds.stdout.readline() == "ready\n"
        yield
    finally:
        holds.communicate("\n", timeout=30)


BUSY = "another asbuilt has been writing"


def test_another_process_that_writes_is_waited_for(repo, impatient, capsys):
    with _another_writes(repo):
        _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
        assert _verify() == 1  # reading needs no lock
        for command in (["ack", "A.md", "-m", "x"], ["compact"], ["rebind"], ["stamp", "--all"]):
            capsys.readouterr()
            assert cli.main(command) == 2 and BUSY in capsys.readouterr().err
        assert pre_commit.main() == 0  # nothing is staged, so there is nothing to wait for
        _commit(repo, blocked=True)
        assert BUSY in capsys.readouterr().out
    assert cli.main(["ack", "A.md", "-m", "x"]) == 0


def test_a_commit_that_has_nothing_to_do_with_the_notes_waits_for_nobody(repo, impatient, monkeypatch, capsys):
    """With `git commit -a` git has the index while the gate waits, so an `ack` that it waited for could not stage what it acked."""
    _note(repo, "Will use `later()`.")
    _commit(repo)
    clean = lambda: _git(repo, "reset", "-q", "--hard")
    related = {
        "code a note is bound to": lambda: _sub(repo, "src/pkg/a.py", "return x", "return x + 1"),
        "a note": lambda: _sub(repo, f"{V}/A.md", "Uses", "It uses"),
        "a name a note waits for": lambda: (repo / "src/pkg/b.py").write_text("def later():\n    pass\n"),
        "a record": lambda: (repo / STAMPS).write_text((repo / STAMPS).read_text() + "\n"),
        "drift.lock is gone": lambda: (repo / "drift.lock").unlink(),
    }
    with _another_writes(repo):
        capsys.readouterr()
        for what, change in related.items():
            change()
            _commit(repo, blocked=True)
            assert BUSY in capsys.readouterr().out, what
            clean()
        # Under the lock is the only place where the gate writes anything.
        monkeypatch.setattr(writer, "replace_file", lambda *_a: pytest.fail("a record was written"))
        before = gitx.run(repo, "ls-files", "-s", "drift.lock", V)
        (repo / "README.md").write_text("hello\n")
        (repo / "src/pkg/c.py").write_text("def other():\n    pass\n")
        _commit(repo)
        assert capsys.readouterr().out == "" and gitx.run(repo, "ls-files", "-s", "drift.lock", V) == before


def test_every_commit_is_refused_while_drift_lock_is_gone(repo, capsys):
    """Also one that has nothing to do with the notes, long after the commit that dropped it."""
    _git(repo, "rm", "-q", "drift.lock")
    _git(repo, "commit", "-qm", "past the gate")
    (repo / "README.md").write_text("hello\n")
    _commit(repo, blocked=True)
    assert "git checkout HEAD -- drift.lock" in capsys.readouterr().out


@pytest.mark.parametrize("torn", ["[[bindings]]\ndoc = \"docs/va", "[[bindings]]\ndoc = \"x\"\n", b"\xff"])
def test_half_a_drift_lock_is_looked_at_again_under_the_lock(repo, torn, monkeypatch, capsys):
    """drift writes it in place, so whoever reads without the lock can see half of it. That is no reason to let a commit pass, or to stop it."""
    whole = (repo / "drift.lock").read_bytes()
    (repo / "README.md").write_text("hello\n")
    _git(repo, "add", "README.md")
    monkeypatch.setattr(st, "LOCK_WAIT_S", 0.3)
    with _another_writes(repo):
        (repo / "drift.lock").write_bytes(torn if isinstance(torn, bytes) else torn.encode())
        assert pre_commit.main() == 1 and BUSY in capsys.readouterr().out
    monkeypatch.setattr(st, "LOCK_WAIT_S", 60)
    flocked = st._flocked

    def finished(*a):  # by the time that the gate has the lock, the other one is done
        (repo / "drift.lock").write_bytes(whole)
        return flocked(*a)
    monkeypatch.setattr(st, "_flocked", finished)
    assert pre_commit.main() == 0 and capsys.readouterr().out == ""


def test_what_an_earlier_commit_left_staged_is_put_right_under_the_lock(repo, impatient, monkeypatch, capsys):
    """After `git commit <path>` the index has the records from before, and a commit of something else would bring those back."""
    old = (repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes()
    _note(repo, "Uses `foo()`.")
    _commit(repo)
    for f, text in zip(("drift.lock", STAMPS), old):
        now = (repo / f).read_bytes()
        (repo / f).write_bytes(text)
        _git(repo, "add", f)
        (repo / f).write_bytes(now)
    (repo / "README.md").write_text("hello\n")
    _git(repo, "add", "README.md")
    with _another_writes(repo):
        before = gitx.run(repo, "ls-files", "-s")
        assert pre_commit.main() == 1 and BUSY in capsys.readouterr().out
        assert gitx.run(repo, "ls-files", "-s") == before
    assert pre_commit.main() == 0 and gitx.changed_files(repo, cached=True) == ["README.md"]


# --- a record is written whole or not at all, whatever the names in it


@pytest.mark.unit
def test_a_file_is_replaced_whole_or_not_at_all(tmp_path, monkeypatch):
    p = tmp_path / "drift.lock"
    writer.replace_file(p, b"one")
    p.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(p)
    writer.replace_file(link, b"two")
    assert p.read_bytes() == b"two" and p.stat().st_mode & 0o777 == 0o600 and link.is_symlink()

    def stopped(tmp, _to):
        assert Path(tmp).name.startswith(".drift.lock.")  # out of sight, and next to it: a rename has to stay on one disk
        raise KeyboardInterrupt
    monkeypatch.setattr(os, "replace", stopped)
    with pytest.raises(KeyboardInterrupt):
        writer.replace_file(p, b"three")
    assert p.read_bytes() == b"two" and sorted(x.name for x in tmp_path.iterdir()) == ["drift.lock", "link"]


def test_every_record_is_written_whole_or_not_at_all(repo, tmp_path, monkeypatch):
    """The gate copied the records back, and `ack` settled a conflict in them, by writing over the file that was there."""
    other = clone(repo, tmp_path / "other")
    stp.stamp(other, V, "A.md", by="t", verdict=st.ACK, reason="other")
    (other / "drift.lock").write_text("version = 1\n")
    mark = "<<<<<<< HEAD\n=======\n>>>>>>> side\n"
    lock, stamps = (repo / "drift.lock"), repo / STAMPS
    writes = {
        "the gate and ack, bringing records back": lambda: staged.copy_records(other, repo, V),
        "ack, settling a conflict": lambda: staged.join(repo, V),
        "a rename, in drift.lock": lambda: drift_io.rename(repo, f"{V}/A.md", f"{V}/C.md"),
        "a rename, in the stamps": lambda: st.rename(repo / V, "A.md", "C.md"),
        "a stamp": lambda: st.put(repo / V, _stamp("C.md")),
        "a deleted note": lambda: st.forget(repo / V, "A.md"),
        "compact": lambda: st.compact(repo / V, {}, V),
    }
    real, was = os.replace, (lock.read_bytes(), stamps.read_bytes())
    for what, write in writes.items():
        for at in (1, 2) if "bringing" in what or "settling" in what else (1,):  # each of the two files
            for f, text in zip((lock, stamps), was):
                f.write_bytes((mark.encode() if "settling" in what else b"") + text)
            before, left = (lock.read_bytes(), stamps.read_bytes()), [at]

            def stopped(a, b, left=left):
                left[0] -= 1
                if left[0] == 0:
                    raise KeyboardInterrupt
                real(a, b)
            monkeypatch.setattr(os, "replace", stopped)
            with pytest.raises(KeyboardInterrupt):
                write()
            monkeypatch.setattr(os, "replace", real)
            assert stamps.read_bytes() == before[1] and (at == 2 or lock.read_bytes() == before[0]), what
            assert sorted(p.name for p in stamps.parent.iterdir()) == [".gitattributes", ".gitignore", "stamps.jsonl"], what


ODD = 'Café "x" a\\b\\.md'  # TOML writes a quote and a backslash as two characters; drift can't read `\u00e9`


def test_a_note_with_any_name_keeps_its_records_when_it_is_renamed(repo):
    """`renamed` replaced text by text, so a name with a quote or a backslash in it stayed behind in drift.lock."""
    (repo / "src/pkg/b.py").write_text("def plain():\n    return 1\n")
    (repo / V / ODD).write_text("# C\n\nUses `plain()` and `foo()`.\n")
    _commit(repo)
    mine = lambda name: {t: s for (d, t), s in drift_io.lock(repo).items() if d == f"{V}/{name}"}
    before = mine(ODD)
    assert before.keys() == {"src/pkg/b.py#plain", "src/pkg/a.py#foo"}
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "commit", "-qam", "skipped the gate")
    for old, new in ((ODD, 'Sub/"y"\\.md'), ('Sub/"y"\\.md', "Z.md"), ("Z.md", ODD)):
        (repo / V / new).parent.mkdir(exist_ok=True)
        _git(repo, "mv", f"{V}/{old}", f"{V}/{new}")
        _commit(repo)
        assert mine(new) == before and mine(old) == {} and st.load(repo / V).notes() == sorted(["A.md", "B.md", new])
        assert _state(repo, new).state == ck.CHANGED  # a rename vouches for nothing
    assert cli.main(["ack", ODD, "-m", "fine"]) == 0
    _commit(repo)
    assert _state(repo, ODD).state == ck.FRESH and drift_io.lock(repo).keys() >= {(f"{V}/{ODD}", t) for t in before}


ONE, TWO = "R\u00e9sum\u00e9.md", "Re\u0301sume\u0301.md"  # one name, as git has it and as a Mac's shell completes it


def _named(r):
    """The names that this note has in drift.lock, and in the stamps."""
    of = lambda names: sorted({n for n in names if not n.isascii()})
    assert (r / "drift.lock").read_text().count("[[bindings]]") == len(drift_io.lock(r))  # none of them is there twice
    return of(d.removeprefix(f"{V}/") for d, _ in drift_io.lock(r)), of(st.load(r / V, as_written=True).notes())


@pytest.fixture
def two_names(repo):
    """A note whose records are also there under a second spelling, as `ack` on a Mac left them up to 0.6.0. Returns a function: `first`
    is whether they are there under git's too."""
    _note(repo, "Uses `foo()`.", ONE)
    _commit(repo)

    def make(first=True):
        st.put(repo / V, replace(st.load(repo / V).latest(ONE), note=TWO))
        lock = repo / "drift.lock"
        head, *bindings = lock.read_text().split("[[")
        lock.write_text("[[".join([head, *(b for b in bindings if first or ONE not in b), *(b.replace(ONE, TWO) for b in bindings if ONE in b)]))
        if not first:
            st.forget(repo / V, ONE)
        _git(repo, "commit", "-qam", "records under two names")
        assert _named(repo) == ([TWO, ONE] if first else [TWO],) * 2
        return repo
    return make


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("args", [["ack", ONE, "A.md", "-m", "still so"], ["ack", "A.md", "-m", "still so"], ["ack"]])
def test_records_under_a_second_spelling_are_settled_by_an_ack(two_names, first, args, capsys):
    """No ack got to them, so the gate blocked every commit to that code, and named the ack that had just been made."""
    r = two_names(first)
    _sub(r, "src/pkg/a.py", "return x", "return x + 1")
    _commit(r, blocked=True)
    assert f"asbuilt ack A.md {shlex.quote(ONE)} -m" in capsys.readouterr().out  # once, by the name that an ack finds
    cli.main(args)
    assert f"joined the records under another spelling of the name: {ONE}\n" in capsys.readouterr().out
    assert _named(r) == ([ONE], [ONE]) and not gitx.unstaged_files(r)
    if ONE not in args:
        assert _state(r, ONE).state == ck.CHANGED  # nobody has answered for it yet
        assert cli.main(["ack", ONE, "A.md", "-m", "still so"]) == 0
    _commit(r)
    assert _verify() == 0


def test_records_under_a_second_spelling_are_settled_by_the_gate_and_by_compact(two_names):
    r = two_names()
    assert stp.compact(r, V)[1] == 3 and _named(r) == ([ONE], [ONE])
    _git(r, "checkout", "--", ".")
    _sub(r, "src/pkg/a.py", "return x", "return x ")  # nothing to ask or to stamp
    _commit(r)
    assert _bound(r) and not gitx.changed_files(r) and _verify() == 0  # two that say the same are one


LATER = "2099-01-01T00:00:00Z"


def _second(r, then, stamped=LATER):
    """The records that `then` makes of the note, under its second spelling and beside those that it had, as `ack` on a Mac left them."""
    lock, path = r / "drift.lock", r / STAMPS
    had = lock.read_text(), path.read_text()
    then()
    made, stamp = [b for b in lock.read_text().split("[[")[1:] if ONE in b], replace(st.load(r / V).latest(ONE), note=TWO, stamped=stamped)
    lock.write_text("[[".join([had[0].rstrip("\n") + "\n\n", *(b.replace(ONE, TWO) for b in made)]))
    path.write_text(had[1])
    st.put(r / V, stamp)
    _git(r, "add", "drift.lock", STAMPS)
    assert _named(r) == ([TWO, ONE],) * 2


def _bound(r):
    """What the note is bound to, by drift.lock and by its one stamp, which agree."""
    s, = st.load(r / V, as_written=True).for_note(ONE)
    assert _named(r) == ([ONE], [ONE]) and {t: b.sig for t, b in s.bindings.items()} == {t: sig for (d, t), sig in drift_io.lock(r).items() if d == f"{V}/{ONE}"}
    return s


@pytest.mark.parametrize("settle", ["gate", "ack", "compact", "rebind"])
def test_an_ack_under_a_second_spelling_that_is_the_newer_one_counts(repo, settle, capsys):
    """It was dropped, because git's spelling had records too, and with it what somebody had answered."""
    _note(repo, "Uses `foo()`.", ONE)
    _commit(repo)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "-A")
    assert cli.main(["ack", "A.md", "-m", "still so"]) == 0
    _second(repo, lambda: cli.main(["ack", ONE, "-m", "I read it"]))
    capsys.readouterr()
    if settle != "gate":
        assert cli.main([settle]) == 0
        assert settle == "compact" or f"joined the records under another spelling of the name: {ONE}\n" in capsys.readouterr().out
        _git(repo, "add", "-A")
    _commit(repo)
    assert _verify() == 0 and _state(repo, ONE).state == ck.FRESH
    assert stp.compact(repo, V) == ((3 if settle == "compact" else 4), 3)  # the others leave both stamps, as a merge does
    s = _bound(repo)
    assert (s.reason, s.stamped, s.acks) == ("I read it", LATER, 1)
    _sub(repo, "src/pkg/a.py", "return x + 1", "return x + 2")
    _commit(repo, blocked=True)


def test_an_older_ack_under_a_second_spelling_undoes_nothing(repo):
    _note(repo, "Uses `foo()`.", ONE)
    _commit(repo)
    _second(repo, lambda: None, "2001-01-01T00:00:00Z")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "-A")
    stp.stamp(repo, V, ONE, by="t", verdict=st.ACK, reason="I read it")
    assert cli.main(["ack", "A.md", "-m", "still so"]) == 0
    _commit(repo)
    assert stp.compact(repo, V)[1] == 3 and _bound(repo).reason == "I read it" and _verify() == 0


def test_code_that_a_note_names_only_by_its_second_spelling_is_still_asked_about(repo, capsys):
    """The newer records were dropped with the binding to `bar`, and the commit that changed `bar` went through."""
    _note(repo, "Uses `foo()`.", ONE)
    _commit(repo)
    _note(repo, "Uses `foo()` and `bar()`.", ONE)
    _second(repo, lambda: stp.stamp(repo, V, ONE, by="t"))
    _git(repo, "commit", "-qam", "past the gate")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    _commit(repo, blocked=True)
    assert f"asbuilt ack B.md {shlex.quote(ONE)} -m" in capsys.readouterr().out
    assert cli.main(["ack", ONE, "B.md", "-m", "still so"]) == 0
    _commit(repo)
    assert _bound(repo).bindings.keys() == {"src/pkg/a.py#foo", "src/pkg/a.py#bar"}


def test_a_note_bound_as_found_does_not_answer_for_the_one_that_somebody_read(repo):
    """`stamp --all` took a note that was acked under its second spelling for one that was never stamped. That stamp is the newer one, and
    it was made after the code had changed."""
    _note(repo, "Uses `foo()`.", ONE)
    _commit(repo)
    read = st.load(repo / V).latest(ONE)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    stp.stamp(repo, V, ONE, by="t", verdict=st.ACK, reason="x")
    found, lock = replace(st.load(repo / V).latest(ONE), reason=st.FOUND, stamped=LATER), (repo / "drift.lock").read_text()
    sig = lambda s: s.bindings["src/pkg/a.py#foo"].sig

    def joined(*stamps):
        st.forget(repo / V, ONE)
        path = repo / STAMPS
        path.write_text(path.read_text() + "".join(s.to_json() + "\n" for s in stamps))
        head, *bindings = lock.split("[[")
        (repo / "drift.lock").write_text("[[".join([head, *(b for b in bindings if ONE not in b), *(gitx.lock_block(f"{V}/{s.note}", "src/pkg/a.py#foo", sig(s)).join(
            ("bindings]]\n", "\n\n")) for s in stamps)]))
        assert _named(repo) == ([TWO, ONE],) * 2
        RecordStore.at(repo, V).one_name()
        return st.load(repo / V, as_written=True).for_note(ONE)
    for a, b in ((ONE, TWO), (TWO, ONE)):
        assert joined(replace(found, note=a), replace(read, note=b)) == [read] == [_bound(repo)] and _state(repo, ONE).state == ck.CHANGED
    other = replace(read, note=TWO, note_hash="of an earlier text")
    assert joined(found, other) == [replace(other, note=ONE), found] and _state(repo, ONE).state == ck.FRESH  # nobody has read this one
    assert joined(found, replace(found, note=TWO, stamped="2098-01-01T00:00:00Z"))[1] == found


@pytest.mark.parametrize("lock, stamps", [(ONE, TWO), (TWO, ONE)], ids=["the stamp is the second", "the binding is the second"])
def test_records_of_which_each_has_another_spelling_are_put_together(two_names, lock, stamps):
    """Whichever of the two was under the second one was dropped, and there was no other."""
    r = two_names()
    p = r / "drift.lock"
    head, *bindings = p.read_text().split("[[")
    p.write_text("[[".join([head, *(b for b in bindings if b.isascii() or lock in b)]))
    st.forget(r / V, ONE if stamps == TWO else TWO)
    assert _named(r) == ([lock], [stamps])
    _git(r, "commit", "-qam", "half and half")
    before = st.load(r / V, as_written=True).latest(stamps)
    assert stp.compact(r, V) == (3, 3) and _bound(r) == replace(before, note=ONE)
    _git(r, "checkout", "--", ".")
    _sub(r, "src/pkg/a.py", "return x", "return x + 1")
    _commit(r, blocked=True)
    assert cli.main(["ack", ONE, "A.md", "-m", "still so"]) == 0
    _commit(r)
    assert _bound(r).acks == 1 and _verify() == 0


@pytest.mark.parametrize("first", [True, False])
def test_code_that_arrives_binds_a_note_that_waited_under_a_second_spelling(two_names, first, capsys):
    """What waited was looked up by the old name, and by then the records had the other."""
    r = two_names(first)
    _note(r, "Uses `foo()`, and `later()` and `more()` once they are there.", ONE)
    stp.stamp(r, V, ONE, by="t")
    waits = st.load(r / V).latest(ONE)
    st.put(r / V, replace(waits, note=TWO, unresolved=["more()"] if first else waits.unresolved))
    if not first:
        st.forget(r / V, ONE)
        drift_io.unlink(r, f"{V}/{ONE}", "src/pkg/a.py#foo")
    _git(r, "commit", "-qam", "it waits")
    assert waits.unresolved == ["later()", "more()"] and _named(r) == ([TWO, ONE] if first else [TWO],) * 2
    (r / "src/pkg/b.py").write_text("def later():\n    return 1\n\n\ndef more():\n    return 2\n")
    _commit(r)
    assert f"now on they are checked. Read whether they describe it as it was built: {ONE} (`later()`, `more()`)" in capsys.readouterr().out
    assert _bound(r).bindings.keys() == {"src/pkg/a.py#foo", "src/pkg/b.py#later", "src/pkg/b.py#more"}


def test_a_note_that_is_known_under_a_second_spelling_is_not_stamped_as_if_nobody_had(two_names, capsys):
    r = two_names(first=False)
    was = st.load(r / V, as_written=True).latest(TWO)
    assert stp.unstamped(r, V) == [] and cli.main(["stamp", "--all"]) == 0 and capsys.readouterr().out == "every committed note has a stamp\n"
    _note(r, "Uses `bar()`.", "New.md")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "past the gate")
    assert stp.unstamped(r, V) == ["New.md"] and cli.main(["stamp", "--all"]) == 0
    assert _bound(r) == replace(was, note=ONE) and st.load(r / V).latest("New.md").reason == st.FOUND
    assert not gitx.unstaged_files(r)


def test_rebind_goes_by_one_spelling(two_names, capsys):
    r = two_names(first=False)
    was = st.load(r / V, as_written=True).latest(TWO)
    for by, bound, reason in (("nothing to bind", was, was.reason), ("an old rule", replace(was, unresolved=["old()"], reason="mine"), "rebind")):
        st.put(r / V, bound)
        _git(r, "commit", "-qam", by, "--allow-empty")
        assert cli.main(["rebind", "--reason", "rebind"]) == 0
        out = capsys.readouterr().out
        assert f"joined the records under another spelling of the name: {ONE}\nThen: git add drift.lock " in out
        assert _bound(r).reason == reason  # that of a stamp which is committed gives way, under whichever name that is
        _git(r, "checkout", "--", ".")


@pytest.mark.parametrize("asked", [["A.md", "-m", "still so", ONE, "-m", "still so"], []])
def test_an_ack_that_fails_halfway_leaves_the_records_as_they_were(two_names, asked, monkeypatch, capsys):
    """What it had written by then stayed, unstaged and without a word, and the next commit was blocked because of that."""
    r = two_names()
    _sub(r, "src/pkg/a.py", "return x", "return x + 1" if asked else "return x  # c")  # not staged, so there is no copy
    before = [(r / p).read_bytes() for p in ("drift.lock", STAMPS)]
    really, seen = drift_io.link, []

    def link(repo, doc, target, **kw):
        seen.append(_named(r))
        if ONE in doc:
            raise drift_io.DriftStopped("drift link timed out")
        return really(repo, doc, target, **kw)
    monkeypatch.setattr(drift_io, "link", link)
    assert cli.main(["ack", *asked]) == 2
    said = capsys.readouterr()
    assert said.out == "" and "drift link timed out" in said.err
    assert seen[0] == ([ONE], [ONE]) and len(seen) > 1  # they were joined, and A.md was acked
    assert [(r / p).read_bytes() for p in ("drift.lock", STAMPS)] == before and gitx.unstaged_files(r) == ["src/pkg/a.py"]
    monkeypatch.undo()
    monkeypatch.chdir(r)
    assert cli.main(["ack", *asked]) == 0
    _commit(r)
    assert _bound(r) and _verify() == 0


def test_a_vault_whose_own_folder_has_an_accent(repo, tmp_path, monkeypatch, capsys):
    """Typed from the root as the shell completes it, no note was found, and the hook for a note that is read said nothing about any."""
    folder = f"docs/{TWO.removesuffix('.md')}"  # on Linux git has it in that form as well
    (repo / V).rename(repo / folder)
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": folder}))
    (repo / folder / TWO).write_text("# R\n\nUses `foo()`.\n")
    (repo / "drift.lock").unlink()
    (repo / folder / ".asbuilt/stamps.jsonl").unlink()
    _commit(repo)
    vault = config.vault_path(repo, folder)
    in_git, = (p.rsplit("/", 1)[1] for p in gitx.paths(repo, "ls-files", "--", folder) if "sum" in p.rsplit("/", 1)[1])
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    link = tmp_path / "link"
    link.symlink_to(repo / folder)
    for base in (folder, repo / folder, link):
        assert stp.find_note(repo, vault, f"{base}/{TWO}") == hooks.in_vault(str(repo / base / TWO), repo, vault) == in_git
        assert stp.find_note(repo, vault, f"{base}/A") == hooks.in_vault(str(repo / base / "A.md"), repo, vault) == "A.md"
    assert hooks.in_vault(str(repo / "src/pkg/a.py"), repo, vault) is hooks.in_vault(str(repo / "README.md"), repo, vault) is None
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo, blocked=True)
    assert cli.main(["ack", f"{folder}/{TWO}", f"{folder}/A.md", "-m", "still so"]) == 0
    _commit(repo)
    assert _verify() == 0


@pytest.mark.parametrize("name", ["Gone.md", ONE])
def test_a_note_with_an_accent_that_was_moved_past_the_gate_is_still_known(repo, name, capsys):
    """Its stamp is found by its text, under the name on the disk. On a Mac that was one that nobody asks for any more."""
    _note(repo, "Uses `foo()`.", name)
    _commit(repo)
    moved = f"Sessions/{name.replace(ONE, TWO)}"
    (repo / V / "Sessions").mkdir(exist_ok=True)
    (repo / V / name).rename(repo / V / moved)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    for _ in ("not staged", "staged"):
        note = stp.find_note(repo, V, moved)
        assert _state(repo, note).state == ck.CHANGED
        assert next(n for n in coverage(repo, V) if n.note == note).stamped
        _git(repo, "add", "-A")


@pytest.mark.unit
def test_a_rename_changes_nothing_else_in_the_file(tmp_path):
    odd = f"{V}/{ODD}"
    head = b"# by hand\r\nversion = 1\r\n"
    rows = [("a.md", "x.py#f", "aa"), (odd, 'we"ird\\p.ts', "bb"), (odd, "y.py", "cc"), ("Z\u2028.md", "é.py", "dd")]
    text = head + b"".join(b"\r\n[[bindings]]\r\n" + gitx.lock_block(*r).replace("\n", "\r\n").encode() + b"\r\n" for r in rows)
    (tmp_path / "drift.lock").write_bytes(text)
    drift_io.rename(tmp_path, odd, "new\\.md")
    assert (tmp_path / "drift.lock").read_bytes() == text.replace(gitx.toml(odd).encode(), gitx.toml("new\\.md").encode())
    assert drift_io.lock(tmp_path) == {(d if d != odd else "new\\.md", t): s for d, t, s in rows}
    drift_io.rename(tmp_path, "new\\.md", odd)
    assert (tmp_path / "drift.lock").read_bytes() == text
    drift_io.rename(tmp_path, "a", "b")  # no such note: `a.md` begins with it
    assert (tmp_path / "drift.lock").read_bytes() == text


@pytest.mark.parametrize("name", ["a\x01b.md", "a\x7fb.md", "a\udce9b.md"])
def test_a_name_that_drift_cannot_write_costs_no_other_note_its_bindings(repo, name, monkeypatch):
    """drift stopped at such a name in the middle of writing, and drift.lock was left with no bindings at all."""
    before = (repo / "drift.lock").read_bytes()
    with pytest.raises(drift_io.DriftError, match="can't hold the name"):
        drift_io.link(repo, f"{V}/{name}", "src/pkg/a.py")
    with pytest.raises(drift_io.DriftError, match="can't hold the name"):
        drift_io.rename(repo, f"{V}/A.md", f"{V}/{name}")
    assert (repo / "drift.lock").read_bytes() == before
    monkeypatch.setattr(drift_io, "_recordable", lambda *a: None)  # as if it were another name that drift stops at
    if name.isascii():
        (repo / V / name).write_text("# N\n")
        with pytest.raises(drift_io.DriftError):
            drift_io.link(repo, f"{V}/{name}", "src/pkg/a.py")
        assert (repo / "drift.lock").read_bytes() == before


def test_a_name_that_drift_cannot_write_is_no_matter_without_bindings(repo):
    _note(repo, "Nothing in backticks.")
    _commit(repo)
    _git(repo, "mv", f"{V}/N.md", f"{V}/a\x01b.md")
    _commit(repo)
    assert st.load(repo / V).notes() == ["A.md", "B.md", "a\x01b.md"]


def test_lines_of_other_notes_stay_as_they_are(tmp_path):
    """Stamps of a newer version have fields that this one doesn't know."""
    odd = b'{"v":3,"note":"m.md", "note_hash":"sha256:9","bindings":{},"new_field":[1,  2],"stamped":"2026-01-01T00:00:00Z"}'
    p = st.stamps_path(tmp_path)
    p.parent.mkdir()
    for s in (_stamp("a.md"), _stamp("z.md")):
        st.put(tmp_path, s)
    p.write_bytes(p.read_bytes().replace(b"\n\n", b"\n\n" + odd + b"\n\n", 1))
    st.put(tmp_path, _stamp("a.md", "cd", "2026-01-02T00:00:00Z"))
    st.rename(tmp_path, "z.md", "b.md")
    st.forget(tmp_path, "a.md")
    assert p.read_bytes().split(b"\n\n") == [_stamp("b.md").to_json().encode(), odd + b"\n"]


# --- what a store keeps, and what a session brings back


def test_a_store_reads_again_after_each_write(repo, monkeypatch):
    records = RecordStore.at(repo, V)
    reads, real = [], drift_io.lock
    monkeypatch.setattr(drift_io, "lock", lambda r: reads.append(r) or real(r))
    for _ in range(3):
        assert records.targets("A.md") == ["src/pkg/a.py#foo"] and records.stamps is records.stamps
    assert len(reads) == 1
    seen = lambda: (records.targets("A.md"), records.stamps.notes(), records.targets("New.md"))
    records.link("A.md", "src/pkg/a.py#bar")
    assert seen() == (["src/pkg/a.py#bar", "src/pkg/a.py#foo"], ["A.md", "B.md"], [])
    records.unlink("A.md", "src/pkg/a.py#foo")
    assert seen()[0] == ["src/pkg/a.py#bar"]
    records.put(_stamp("C.md"))
    assert seen()[1] == ["A.md", "B.md", "C.md"]
    (repo / V / "A.md").rename(repo / V / "New.md")
    records.rename("A.md", "New.md")
    assert seen() == ([], ["B.md", "C.md", "New.md"], ["src/pkg/a.py#bar"])
    records.forget("New.md")
    assert seen() == ([], ["B.md", "C.md"], [])
    with records.writing():
        pass
    RecordStore.at(repo, V).put(_stamp("D.md"))  # as another command would
    with records.writing():  # whoever gets the lock reads what the one before wrote
        assert seen()[1] == ["B.md", "C.md", "D.md"]
    assert records.compact(moves.CodeView(records.ws)) == (3, 1) and seen()[1] == ["B.md"]
    p = repo / "drift.lock"
    p.write_text("<<<<<<< HEAD\n=======\n>>>>>>> side\n" + p.read_text())
    assert records.join() == ["drift.lock"] and records.targets("B.md") == ["src/pkg/a.py#bar"]


def test_drift_lock_is_read_as_it_is_now(tmp_path):
    """It was parsed once for each inode, time and size of the file, and a file can change without changing those."""
    p = tmp_path / "drift.lock"
    text = lambda sig: f"version = 1\n\n[[bindings]]\n{gitx.lock_block('a.md', 'p.py', sig)}\n"
    for sig in ("aaaa", "bbbb"):
        p.write_text(text(sig))
        os.utime(p, ns=(10**18, 10**18))
        assert drift_io.lock(tmp_path) == {("a.md", "p.py"): sig}


@pytest.mark.unit
def test_a_stamp_whose_note_is_gone_costs_one_look_through_the_vault(tmp_path, monkeypatch):
    """Such a stamp made every read of the stamps hash every note, and a command reads them often."""
    for i in range(20):
        (tmp_path / f"n{i}.md").write_text(f"# {i}\n")
    (tmp_path / "now.md").write_text("# moved\n")
    st.put(tmp_path, replace(_stamp("was.md"), note_hash=st.note_hash("# moved\n")))
    st.put(tmp_path, replace(_stamp("gone.md"), note_hash=st.note_hash("# gone\n")))
    hashed, real = [], st.note_hash
    monkeypatch.setattr(st, "note_hash", lambda text: hashed.append(text) or real(text))
    records = RecordStore(Workspace(tmp_path, tmp_path, "", config.Config()))
    with records.writing():
        for i in range(5):
            assert records.stamps.notes() == ["gone.md", *(f"n{k}.md" for k in range(i)), "now.md"]
            assert records.former_names("now.md") == ["was.md"]
            records.put(_stamp(f"n{i}.md"))
    assert len(hashed) == 21


def test_a_session_needs_the_lock_and_brings_back_nothing_by_itself(repo):
    records = RecordStore.at(repo, V)
    with pytest.raises(RuntimeError, match="needs the lock"), SnapshotSession(records, seed_records_from_repo=True):
        pass
    before = (repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes()
    here = lambda: ((repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes())
    _ack(repo, "A.md")  # not staged
    acked = here()
    with records.writing():
        for seeded in (True, False):
            with SnapshotSession(records, seed_records_from_repo=seeded) as session:
                root = session.ws.files_root
                assert session.ws.is_copy and session.ws.git_root == repo and (root / "src/pkg/a.py").is_file()
                assert ((root / "drift.lock").read_bytes(), (root / STAMPS).read_bytes()) == (acked if seeded else before)
                session.records.put(_stamp("New.md"))
            assert not root.exists() and here() == acked
            with pytest.raises(RuntimeError, match="is over"):
                session.commit_records()
        with contextlib.suppress(ZeroDivisionError), SnapshotSession(records, seed_records_from_repo=True) as session:
            root = session.ws.files_root
            session.records.put(_stamp("New.md"))
            1 / 0  # noqa: B018
        assert not root.exists() and here() == acked
        with SnapshotSession(records, seed_records_from_repo=True) as session:
            session.records.put(_stamp("New.md"))
            assert "New.md" not in records.stamps.notes()
            session.commit_records()
            assert "New.md" in records.stamps.notes()
            session.discard()
            session.discard()
    assert gitx.unstaged_files(repo) == [] and gitx.changed_files(repo, cached=True) == [STAMPS]


@pytest.mark.parametrize("above", ["broken", "read-only", "fine"])
def test_a_repository_above_the_temporary_files_has_no_part_in_it(repo, tmp_path, monkeypatch, above):
    """The lock of a copy was looked for all the way up: with a repository around the temporary files, one in somebody's home or
    an empty `/tmp/.git`, no commit passed, or unrelated projects waited for each other."""
    around = tmp_path / "home"
    (around / "tmp").mkdir(parents=True)
    if above == "broken":
        (around / ".git").mkdir()
    else:
        _git(tmp_path, "init", "-q", str(around))
    before = sorted((around / ".git").iterdir())
    if above == "read-only":
        (around / ".git").chmod(0o555)
    monkeypatch.setattr(tempfile, "tempdir", str(around / "tmp"))
    try:
        _note(repo, "Uses `foo()`.")
        _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
        _git(repo, "add", "-A")
        assert cli.main(["ack", "B.md", "-m", "fine"]) == 0
        _commit(repo)
    finally:
        (around / ".git").chmod(0o755)
    assert sorted((around / ".git").iterdir()) == before and not list((around / "tmp").iterdir()) and _verify() == 0


def test_records_that_git_does_not_take_stay_as_they_were(repo, capsys):
    """The copy is brought back before it is staged. With `*.lock` in .gitignore the copy had none of the bindings, and they were
    written over by a commit that was then blocked."""
    (repo / ".gitignore").write_text("*.lock\n")
    _git(repo, "rm", "-q", "--cached", "drift.lock")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-qm", "ignored")
    records = lambda: ((repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes(), gitx.run(repo, "ls-files", "-s"))
    _note(repo, "Uses `foo()`.")
    _git(repo, "add", "-A")
    before = records()
    _commit(repo, blocked=True)
    assert records() == before and "nothing was recorded" in capsys.readouterr().out
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    _git(repo, "add", "-A")
    before = records()
    for command in (["ack", "B.md", "-m", "x"], ["ack"]):  # it said "acked and staged: B.md", and then that nothing was recorded
        assert cli.main(command) == 2
        out, err = capsys.readouterr()
        assert not out and "nothing was recorded" in err and "ignored by one of your .gitignore" in err
    assert records() == before


@pytest.mark.parametrize("fresh", [False, True])
def test_neither_record_is_staged_if_git_refuses_one(repo, fresh, capsys):
    """`git add` of two files, one of them ignored, fails and stages the other: a blocked commit left drift.lock in the index with
    bindings that no file had, or as a file that wasn't there."""
    (repo / ".gitignore").write_text("*.jsonl\n")
    _git(repo, "rm", "-q", "--cached", STAMPS)
    if fresh:  # as before the first commit after `asbuilt init`
        _git(repo, "rm", "-q", "drift.lock")
        (repo / STAMPS).unlink()
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-qm", "ignored")
    read = lambda p: p.read_bytes() if p.exists() else None
    records = lambda: (read(repo / "drift.lock"), read(repo / STAMPS), gitx.run(repo, "ls-files", "-s"))
    _note(repo, "Uses `foo()`.")
    _git(repo, "add", "-A")
    before = records()
    _commit(repo, blocked=True)
    assert records() == before and (before[0] is None) == fresh
    out = capsys.readouterr().out
    assert "nothing was recorded" in out and "ignored by one of your .gitignore" in out
    assert not gitx.run(repo, "status", "--porcelain", "--", "drift.lock")


@pytest.mark.parametrize("command", [["ack", "A.md", "-m", "fine"], ["stamp", "--all"]])
def test_a_command_that_finds_the_index_taken_says_what_is_left_to_do(repo, command, capsys):
    """As in `git commit -a`, which keeps the index to itself while the gate waits for whoever writes the records."""
    if command[0] == "ack":
        _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    else:
        _note(repo, "Uses `foo()`.")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "past the gate")
    (repo / ".git/index.lock").touch()
    assert cli.main(command) == 2
    out, err = capsys.readouterr()
    assert not out and "the records are written, but git can't stage them" in err and f"git add drift.lock {STAMPS}" in err
    (repo / ".git/index.lock").unlink()
    _git(repo, "add", "drift.lock", STAMPS)
    _commit(repo)
    assert _verify() == 0


def test_a_rename_that_stops_halfway_changes_neither_record(repo, monkeypatch):
    here = lambda: ((repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes())
    before, records = here(), RecordStore.at(repo, V)
    (repo / V / "A.md").rename(repo / V / "C.md")

    def stopped(*_a):
        raise OSError("no space left")
    with monkeypatch.context() as m:
        m.setattr(st, "_write", stopped)
        with pytest.raises(OSError, match="no space"):
            records.rename("A.md", "C.md")
        assert here() == before and records.bound_notes() == {"A.md", "B.md"}
        st.rename(repo / V, "Nobody.md", "C.md")  # a note without stamps has nothing to write
    records.rename("A.md", "C.md")
    assert records.bound_notes() == {"B.md", "C.md"} and records.stamps.notes() == ["B.md", "C.md"]


def test_an_ack_makes_no_lock_without_the_other_notes(repo, capsys):
    """After `git rm drift.lock` it wrote one with only its own bindings, and said that every note was reconciled."""
    _git(repo, "rm", "-q", "drift.lock")
    for command in (["ack"], ["ack", "A.md", "-m", "x"]):
        assert cli.main(command) == 2 and "git checkout HEAD -- drift.lock" in capsys.readouterr().err
    assert not (repo / "drift.lock").exists()


# --- the settings of the tree that is looked at


SETTINGS = [  # what is staged says one thing, and the file here another
    ({"snapshot_globs": ["N.md"]}, {}, ck.SNAPSHOT, []),
    ({}, {"snapshot_globs": ["N.md"]}, ck.FRESH, ["src/pkg/a.py#foo", "src/pkg/m.ts"]),
    ({"path_anchors": "default-export"}, {}, ck.FRESH, ["src/pkg/a.py#foo"]),
    ({}, {"path_anchors": "default-export"}, ck.FRESH, ["src/pkg/a.py#foo", "src/pkg/m.ts"]),
    ({"ignore_paths": ["src/pkg/m.ts"]}, {}, ck.FRESH, ["src/pkg/a.py#foo"]),
    ({}, {"ignore_paths": ["src/**"]}, ck.FRESH, ["src/pkg/a.py#foo", "src/pkg/m.ts"]),
]


@pytest.mark.parametrize("staged_says, file_says, state, binds", SETTINGS)
def test_a_commit_is_judged_by_the_settings_that_are_in_it(repo, staged_says, file_says, state, binds, capsys):
    """Whether a note is a dated record, and which paths are out of scope, came from the file here; the stamp went by the staged one."""
    cfg = repo / ".asbuilt/config.json"
    write = lambda says: cfg.write_text(json.dumps({"vault": V, **says}))
    (repo / "src/pkg/m.ts").write_text("export const m = 1;\n")
    _note(repo, "Uses `foo()`, see `src/pkg/m.ts`.")
    write(staged_says)
    _git(repo, "add", "-A")
    write(file_says)
    assert pre_commit.main() == 0
    _git(repo, "commit", "-qm", "x")
    s = st.load(repo / V).latest("N.md")
    assert sorted(s.bindings) == binds and s.snapshot == (state == ck.SNAPSHOT)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "src")
    capsys.readouterr()
    assert pre_commit.main() == 1  # A is about it too, whatever the file here says of src/
    assert ('"N" is CHANGED' in capsys.readouterr().out) == (state == ck.FRESH)
    write(staged_says)
    assert _verify() == 1 and _state(repo, "N.md").state == (ck.CHANGED if state == ck.FRESH else state)


@pytest.mark.parametrize("text", ['{"vault": "docs/other"}', "{}", None, "{"])
def test_an_edit_of_the_settings_that_is_not_staged_does_not_switch_the_gate_off(repo, text, capsys):
    """Which vault there is came from the file here: with another one in it, or none, a commit passed that should have asked."""
    cfg = repo / ".asbuilt/config.json"
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "-A")
    if text is None:
        cfg.unlink()
    else:
        cfg.write_text(text)
    assert pre_commit.main() == 1 and '"A" is CHANGED' in capsys.readouterr().out


def test_where_code_is_comes_from_the_settings_in_the_commit(repo, capsys):
    """`code_roots`, for the guess whether a commit brings what a note waits for."""
    cfg = repo / ".asbuilt/config.json"
    write = lambda *roots: cfg.write_text(json.dumps({"vault": V, "code_roots": roots}))
    write("src")
    _note(repo, "Will use `later_on()`.")
    _commit(repo)
    (repo / "lib").mkdir()
    (repo / "lib/x.py").write_text("def later_on():\n    return 1\n")
    write("src", "lib")
    _git(repo, "add", "-A")
    write("src")
    capsys.readouterr()
    assert pre_commit.main() == 0 and "is here, and from now on they are checked" in capsys.readouterr().out
    assert sorted(st.load(repo / V).latest("N.md").bindings) == ["lib/x.py#later_on"]


def test_settings_that_git_stores_in_another_form(repo):
    """git-lfs and git-crypt: what git stores is not what the file says, and every commit was blocked for settings that aren't JSON."""
    _git(repo, "config", "filter.rot.clean", "tr a-z n-za-m")
    _git(repo, "config", "filter.rot.smudge", "tr a-z n-za-m")
    (repo / ".gitattributes").write_text("*.json filter=rot\n")
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "ignore_paths": ["x/**"]}')
    _commit(repo)
    assert "vault" not in gitx.blob_at(repo, "HEAD", ".asbuilt/config.json") and workspace.staged_config(repo).ignore_paths == ("x/**",)


def test_a_copy_goes_by_its_own_settings(repo, tmp_path):
    ws = Workspace.at(repo, V)
    copy = tmp_path / "copy"
    copy.mkdir()
    assert ws.with_files_root(copy).config == ws.config  # it has none: a clone may keep them out of git
    (copy / ".asbuilt").mkdir()
    (copy / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "ignore_paths": ["x/**"]}')
    there = ws.with_files_root(copy)
    assert there.ignored("x/a.py") and not ws.ignored("x/a.py") and (there.git_root, there.vault, there.is_copy) == (repo, copy / V, True)
    with pytest.raises(AttributeError):
        ws.config = there.config
    assert workspace.staged_config(repo) == ws.config
    (repo / ".asbuilt/config.json").write_text("{")  # not staged, so no matter
    assert workspace.staged_config(repo) == ws.config


def test_a_check_that_plans_goes_by_the_settings_of_the_copy(repo):
    """`check` asked what the edited text binds with the settings of the checkout, and not of the tree it looked at."""
    (repo / "src/pkg/m.ts").write_text("export const m = 1;\n")
    _note(repo, "Uses `foo()`.")
    _commit(repo)
    _note(repo, "Uses `foo()`, see `src/pkg/m.ts`.")
    drift_io.link(repo, f"{V}/N.md", "src/pkg/m.ts")  # as after a conflict that was settled for one side
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    assert ck.check(repo, V, "N.md", compare_edited=True).reasons == [ck.NO_STAMP]
    with staged.tree(repo, V) as root:
        (root / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "path_anchors": "default-export"}))
        assert ck.check(root, V, "N.md", git_repo=repo, compare_edited=True).reasons == [ck.EDITED]


# --- what drift said, and what it didn't get to say


def _drift_says(monkeypatch, *answers):
    """Have drift end like this: an exit code with what it prints, or an exception. Returns what it was asked."""
    asked, left = [], list(answers)

    def run(cmd, **kw):
        asked.append(cmd[1:])
        said = left.pop(0)
        if isinstance(said, BaseException):
            raise said
        return subprocess.CompletedProcess(cmd, said[0], said[1], "")
    monkeypatch.setattr(drift_io, "binary", lambda repo=None: "drift")
    monkeypatch.setattr(drift_io.subprocess, "run", run)
    monkeypatch.setattr(drift_io, "_FINGERPRINTS", {})
    return asked


@pytest.mark.unit
@pytest.mark.parametrize("failure", [subprocess.TimeoutExpired("drift", 20), OSError("too many open files"), (-9, ""), (1, "error: AccessDenied")])
def test_a_drift_that_gave_no_answer_is_asked_again(monkeypatch, failure):
    """A fingerprint that timed out once was None from then on, which reads as "there is no such name in this text"."""
    asked = _drift_says(monkeypatch, failure, (0, "linked (sig:abc123)"))
    assert drift_io.fingerprint("a.py#f", b"x") is None
    assert [drift_io.fingerprint("a.py#f", b"x") for _ in range(3)] == ["abc123"] * 3 and len(asked) == 2


@pytest.mark.unit
def test_a_fingerprint_that_is_not_there_is_asked_for_once(monkeypatch):
    asked = _drift_says(monkeypatch, (1, "error: cannot compute fingerprint for target: a.py#f"), (1, "error: target not found: a.py#g"), (0, "sig:ab"))
    for _ in range(2):
        assert [drift_io.fingerprint(t, b"x") for t in ("a.py#f", "a.py#g")] == [None, None]
    assert drift_io.fingerprint("a.py#f", b"y") == "ab" and len(asked) == 3
    assert all(len(content) == 64 for _, _, content in drift_io._FINGERPRINTS)  # a hash, and not the file


@pytest.mark.unit
def test_the_fingerprints_that_are_kept_have_a_limit(monkeypatch):
    monkeypatch.setattr(drift_io, "_MOST", 3)
    asked = _drift_says(monkeypatch, *[(0, f"sig:{i}") for i in range(6)])
    for i in range(5):
        assert drift_io.fingerprint("a.py", b"%d" % i) == str(i)
    assert len(drift_io._FINGERPRINTS) == 3 and drift_io.fingerprint("a.py", b"4") == "4" and len(asked) == 5
    assert drift_io.fingerprint("a.py", b"0") == "5"  # the first was dropped


def test_what_drift_really_says(repo):
    """The two answers above are drift's own words, and the only ones that are kept."""
    code = b"def f():\n    return 1\n"
    drift_io._FINGERPRINTS.clear()
    assert drift_io.fingerprint("a.py#f", code) and drift_io.fingerprint("a.py#nope", code) is None
    assert drift_io.fingerprint("a.py#f", b"x = 1\n") is None
    assert len(drift_io._FINGERPRINTS) == 3


STOPS = {
    "a timeout": lambda cmd: subprocess.TimeoutExpired(cmd, 20),
    "killed": lambda cmd: subprocess.CompletedProcess(cmd, -9, "", ""),
    "never started": lambda cmd: OSError("too many open files"),
}


@pytest.fixture(params=STOPS)
def drift_stops(request, monkeypatch):
    """A drift that doesn't get to an answer when it is asked to bind `foo`, which comes after `bar`, or to drop it; until this
    is cleared."""
    real, on = subprocess.run, [1]

    def run(cmd, **kw):
        if on and cmd[1] in ("link", "unlink") and cmd[3].endswith("#foo"):
            said = STOPS[request.param](cmd)
            if isinstance(said, BaseException):
                raise said
            return said
        return real(cmd, **kw)
    monkeypatch.setattr(subprocess, "run", run)
    return on


def test_a_drift_that_stops_while_a_note_is_stamped_stops_the_stamp(repo, drift_stops, capsys):
    """The note was stamped without that name, as if it had never been in the code: a change to it passed from then on."""
    _note(repo, "Uses `foo()` and `bar()`.")
    here = lambda: ((repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes())
    before = here()
    assert cli.main(["stamp", "N.md"]) == 2 and "drift link" in capsys.readouterr().err
    assert here() == before  # the binding to bar, too, which it had made by then
    _commit(repo, blocked=True)
    assert here() == before and "drift link" in capsys.readouterr().out
    drift_stops.clear()
    _commit(repo)
    assert sorted(st.load(repo / V).latest("N.md").bindings) == ["src/pkg/a.py#bar", "src/pkg/a.py#foo"]


@pytest.mark.parametrize("now", ["# A\n\nUses `bar()`.\n", "---\nasbuilt: snapshot\n---\n# A\n\nUsed `foo()`.\n"])
def test_a_drift_that_stops_while_a_binding_is_dropped_stops_the_stamp(repo, drift_stops, now, capsys):
    """The note was stamped, and the binding stayed: the note was asked about for changes that it has nothing to do with."""
    (repo / V / "A.md").write_text(now)
    here = lambda: ((repo / "drift.lock").read_bytes(), (repo / STAMPS).read_bytes())
    before = here()
    assert cli.main(["stamp", "A.md"]) == 2 and "drift unlink" in capsys.readouterr().err
    assert here() == before
    _commit(repo, blocked=True)
    assert here() == before and "drift unlink" in capsys.readouterr().out
    drift_stops.clear()
    _commit(repo)
    assert "src/pkg/a.py#foo" not in RecordStore.at(repo, V).targets("A.md")


def test_stamping_all_can_be_run_again_after_it_stopped(repo, drift_stops, capsys):
    """The note it had stopped at had some of its bindings, so the next run took it for stamped and said that every note was."""
    for name in ("K.md", "L.md", "M.md"):
        _note(repo, "Uses `bar()`" + (" and `foo()`." if name == "L.md" else "."), name=name)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    assert cli.main(["stamp", "--all"]) == 2
    assert st.load(repo / V).notes() == ["A.md", "B.md", "K.md"] == sorted(RecordStore.at(repo, V).bound_notes())
    drift_stops.clear()
    capsys.readouterr()
    assert cli.main(["stamp", "--all"]) == 0 and "bound 2 of 2 notes" in capsys.readouterr().out
    assert st.load(repo / V).notes() == ["A.md", "B.md", "K.md", "L.md", "M.md"] and _verify() == 0


def test_a_copy_of_the_staged_tree_has_the_drift_of_its_repository(repo, tmp_path, monkeypatch):
    """The copy has no git settings, and `git config asbuilt.drift` is how a hook without a PATH finds drift."""
    real, log = drift_io.binary(), tmp_path / "log"
    exe = tmp_path / "ours" / "drift"
    exe.parent.mkdir()
    exe.write_text(f'#!/bin/sh\necho "$1" >> "{log}"\nexec "{real}" "$@"\n')
    exe.chmod(0o755)
    monkeypatch.setattr(drift_io, "_DIRS", ())
    monkeypatch.setattr(drift_io.shutil, "which", lambda name: None)  # not on PATH
    _git(repo, "config", "asbuilt.drift", str(exe))
    _note(repo, "Uses `foo()`.")
    _commit(repo)
    assert log.read_text().split() == ["link"]
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "-A")
    log.unlink()
    assert cli.main(["ack", "A.md", "N.md", "-m", "fine"]) == 0 and log.read_text().split() == ["link", "link"]


# --- what needs no lock, and what starts without much


def test_a_hook_that_only_reads_takes_no_lock(repo, monkeypatch, capsys):
    """A deadline ends the process where it is, so nothing under one may be writing, or waiting to."""
    def refuse(_vault):
        raise AssertionError("a hook with a deadline locked the records")
    monkeypatch.setattr(st, "writing", refuse)
    monkeypatch.setattr(writer, "replace_file", refuse)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    given = json.dumps({"cwd": str(repo), "tool_name": "Read", "tool_input": {"file_path": str(repo / V / "A.md")}, "session_id": "s"})
    for hook in (read_gate, stop_heads_up):
        monkeypatch.setattr("sys.stdin", io.StringIO(given))
        assert hook.main() == 0
        out = capsys.readouterr().out
        assert ("A.md" in out or "src/pkg/a.py#foo: body changed" in out) and "failed to run" not in out
