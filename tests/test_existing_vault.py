"""A vault that was there before asbuilt. A commit stamps the notes it adds or edits, so nothing ever got to
the ones committed earlier: following the quick start on such a vault gave a gate that checked nothing, and
`verify` said "0 stamped notes" and passed. Five of an adopter's notes had been like that all along."""

import json

import pytest

from asbuilt import cli, gitx, stamp as stp, stamps as st
from _helpers import V, _commit, _git, _sub


@pytest.fixture
def old(repo):
    """The fixture's two stamped notes, and three committed past the gate: one names code, one something that
    is gone, one nothing."""
    (repo / V / "Old.md").write_text("# Old\n\n`foo()` returns its argument, and `gone_now()` helps.\n")
    (repo / V / "Prose.md").write_text("# Prose\n\nWhy we do it this way.\n")
    (repo / V / "Log.md").write_text("---\nasbuilt: snapshot\n---\n# Log\n\nWe wrote `foo()`.\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qnm", "past the gate")
    return repo


def test_verify_and_init_say_which_notes_nothing_checks(old, capsys):
    assert stp.unstamped(old, V) == ["Old.md", "Prose.md"]
    assert cli.main(["verify"]) == 0
    out = capsys.readouterr().out
    assert "1 note was committed without the gate" in out and "asbuilt stamp --all" in out and "Old.md" in out and "Prose.md" not in out
    assert cli.main(["init", "--no-claude", "--no-agents-block"]) == 0
    assert "asbuilt stamp --all" in capsys.readouterr().out


def test_stamp_all_binds_them_and_the_gate_asks_from_then_on(old, capsys):
    before = {n: st.load(old / V).latest(n) for n in ("A.md", "B.md")}
    assert cli.main(["stamp", "--all"]) == 0
    said = capsys.readouterr().out
    assert "bound 1 of 2 notes" in said and "Nobody has checked" in said and "1 name in them matches nothing" in said
    assert set(gitx.changed_files(old, cached=True)) == {"drift.lock", f"{V}/.asbuilt/stamps.jsonl"}
    now = st.load(old / V)
    assert {n: now.latest(n) for n in before} == before  # nobody else's stamp is touched
    assert now.latest("Old.md").verdict == st.INITIAL and now.latest("Old.md").reason == st.FOUND
    _commit(old)
    assert cli.main(["verify"]) == 0 and "without the gate" not in capsys.readouterr().out
    assert cli.main(["stamp", "--all"]) == 0 and "every committed note has a stamp" in capsys.readouterr().out
    _sub(old, "src/pkg/a.py", "return x", "return x + 1")
    _commit(old, blocked=True)
    assert "Old" in capsys.readouterr().out


def test_a_note_being_edited_is_left_to_its_commit(old):
    _sub(old, f"{V}/Old.md", "helps", "helped")
    assert stp.unstamped(old, V) == ["Prose.md"]
    _commit(old)
    assert st.load(old / V).latest("Old.md").reason != st.FOUND
    (old / V / "New.md").write_text("`bar()`\n")
    assert stp.unstamped(old, V) == ["Prose.md"]


def test_nobody_checked_it_until_somebody_does(old, capsys):
    """A stamp made in bulk is no evidence that a note is right, and an upgrade or a comment edit doesn't make it one."""
    cli.main(["stamp", "--all"])
    _commit(old)
    brief = lambda: (cli.main(["brief"]), capsys.readouterr().out)[1]
    assert "1 note bound as found, and never checked by anybody: Old.md" in brief()
    _sub(old, "src/pkg/a.py", "# c1", "# c2")
    _commit(old)  # acked by the gate
    cli.main(["rebind"])
    assert st.load(old / V).latest("Old.md").reason == st.FOUND and "never checked by anybody" in brief()
    assert cli.main(["ack", "Old.md", "-m", "read it next to foo()"]) == 0
    capsys.readouterr()
    assert "never checked by anybody" not in brief()


@pytest.mark.parametrize("args", [[], ["A.md", "--all"], ["--all", "--ack", "--reason", "x"]])
def test_stamp_wants_one_note_or_all(repo, args, capsys):
    assert cli.main(["stamp", *args]) == 2 and "asbuilt stamp:" in capsys.readouterr().err


def test_init_knows_the_vault_it_set_up(repo):
    """After an upgrade or in a new clone, the messages say to run `asbuilt init`: that has to be enough."""
    assert cli.main(["init", "--no-claude", "--no-agents-block"]) == 0
    assert json.loads((repo / ".asbuilt/config.json").read_text())["vault"] == V


NEEDS_A_VAULT = [["verify"], ["verify", "--json"], ["check", "A.md"], ["affected"], ["coverage"], ["brief"], ["ack"], ["stamp", "--all"], ["rebind"], ["compact"], ["init"]]


def test_without_settings_nothing_was_checked(repo, capsys):
    """`verify` ended with 1, which says that a note needs somebody."""
    _git(repo, "rm", "-rq", "--cached", "--ignore-unmatch", ".asbuilt")
    (repo / ".asbuilt/config.json").unlink()
    for command in NEEDS_A_VAULT:
        assert cli.main(command) == 2, command
        out, err = capsys.readouterr()
        assert not out and "which folder holds the notes?" in err and "`asbuilt init --vault <path>`" in err, command


def test_outside_a_repository_it_asks_for_the_vault(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["verify"]) == 2 and "which folder holds the notes?" in capsys.readouterr().err


def test_settings_that_were_deleted_are_not_replaced(repo, capsys):
    """With the vault alone from git, notes would be judged without the other settings, and `init` would write new ones without them."""
    p = repo / ".asbuilt/config.json"
    p.write_text(json.dumps({"vault": V, "ignore_paths": ["gen/**"]}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qnm", "settings")
    p.unlink()
    for command in [*NEEDS_A_VAULT, ["init", "--vault", V], ["new-vault", V]]:
        assert cli.main(command) == 2, command
        err = capsys.readouterr().err
        assert "git still has it" in err and "`git checkout -- .asbuilt/config.json` brings it back" in err and "`git add -A`" in err, command
    assert not p.exists()
    _git(repo, "checkout", "--", ".asbuilt/config.json")
    assert cli.main(["init", "--no-claude", "--no-agents-block"]) == 0 and json.loads(p.read_text())["ignore_paths"] == ["gen/**"]
    p.unlink()
    _git(repo, "add", "-A")
    assert cli.main(["init", "--vault", V, "--no-claude", "--no-agents-block"]) == 0 and "ignore_paths" not in json.loads(p.read_text())
