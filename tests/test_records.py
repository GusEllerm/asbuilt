"""The records (stamps and drift.lock) under everything git and parallel agents do to them: a note must
never stop being checked without a word. Each test is a way it did, found in review or in an adopter."""

import os
import shutil
import subprocess
import sys

import pytest

from asbuilt import check as ck, cli, config, drift_io, githook, install, stamp as stp, stamps as st
from asbuilt.hooks import pre_commit

pytestmark = pytest.mark.skipif(shutil.which("drift") is None, reason="drift is not installed")
V = "docs/vault"
STAMPS = f"{V}/.asbuilt/stamps.jsonl"


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """Notes A (`foo`) and B (`bar`), stamped, committed; the gate is called, not installed as a hook."""
    r = (tmp_path / "r").resolve()
    (r / "src/pkg").mkdir(parents=True)
    (r / "docs/vault").mkdir(parents=True)
    (r / ".asbuilt").mkdir()
    (r / ".asbuilt/config.json").write_text('{"vault": "docs/vault"}')
    (r / "docs/vault/.asbuilt").mkdir()
    (r / "docs/vault/.asbuilt/.gitignore").write_text("cache/\n")
    install.install_attributes(r / "docs/vault/.asbuilt", install.Writer(r))
    (r / "src/pkg/a.py").write_text("def foo(x):\n    # c1\n    return x\n\n\n\n\n\n\n\ndef bar(y):\n    return y\n")
    (r / "docs/vault/A.md").write_text("# A\n\nUses `foo()`.\n")
    (r / "docs/vault/B.md").write_text("# B\n\nUses `bar()`.\n")
    _git(r, "init", "-q", "-b", "main")
    monkeypatch.chdir(r)
    _commit(r)
    return r


def _commit(r, *paths, blocked=False):
    _git(r, "add", *(paths or ("-A",)))
    assert pre_commit.main() == int(blocked)
    if not blocked:
        _git(r, "commit", "-qm", "x")


def _sub(r, path, a, b):
    p = r / path
    assert a in p.read_text()
    p.write_text(p.read_text().replace(a, b))


def _ack(r, note):
    stp.stamp(r, "docs/vault", note, by="t", verdict=st.ACK, reason="still right")


def _verify(*a):
    return cli.main(["verify", *a])


def _state(r, note="A.md"):
    return ck.check(r, "docs/vault", note)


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
        m.setattr(drift_io, "check_json", lambda r: (_ for _ in ()).throw(drift_io.DriftError("drift check: bad JSON")))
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
    assert config.load(repo)["vault"] == "docs/vault"
    (repo / ".asbuilt/config.json").write_text('{"vault": "%s"}' % spelling)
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
    from dataclasses import replace
    p.write_text(p.read_text() + "\n" + replace(old, stamped="2999-01-01T00:00:00Z").to_json() + "\n")
    _ack(repo, "A.md")


def test_compact_drops_the_bindings_of_deleted_notes(repo):
    (repo / "docs/vault/B.md").unlink()
    assert stp.compact(repo, "docs/vault") == (2, 1)
    assert {d for d, _ in drift_io.lock(repo)} == {"docs/vault/A.md"}


def test_a_later_versions_stamp_field_is_ignored():
    line = st.Stamp("a.md", "h", {}, {}, [], "t", "me", st.INITIAL).to_json()
    assert st.Stamp.from_json(line.replace('"by":', '"new_field":1,"by":')).by == "me"


def test_rebind_keeps_who_said_what_about_a_note(repo):
    """An ack that wasn't committed yet had its reason in one place, and `rebind` wrote its own over it. Its `--by` was lost."""
    config = lambda how: (repo / ".asbuilt/config.json").write_text(f'{{"vault": "docs/vault", "path_anchors": {how}}}')  # noqa: E731
    says = lambda: (s := st.load(repo / V).latest("A.md")).by + ": " + s.reason  # noqa: E731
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
