"""The command line as people and agents use it (P39)."""

import json
import subprocess

import pytest

from asbuilt import audit as au, cli, drift_io, stamp as stp
from asbuilt.hooks import pre_commit, stop_heads_up
from _helpers import needs_drift


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout


@pytest.mark.unit
def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code == 0 and capsys.readouterr().out.startswith("asbuilt ")


def test_a_note_can_be_named_from_the_vault_the_root_or_here(mini_repo, monkeypatch):
    names = ["Modules/a.md", "Modules/a", "vault/Modules/a.md", str(mini_repo / "vault/Modules/a.md")]
    assert {stp.find_note(mini_repo, "vault", n) for n in names} == {"Modules/a.md"}
    monkeypatch.chdir(mini_repo / "vault/Modules")
    assert stp.find_note(mini_repo, "vault", "a.md") == "Modules/a.md"
    (mini_repo / "mods").symlink_to(mini_repo / "vault/Modules")  # a link from outside to a folder in it
    assert stp.find_note(mini_repo, "vault", "../../mods/a.md") == stp.find_note(mini_repo, "vault", str(mini_repo / "mods/a")) == "Modules/a.md"
    for bad in ("Modules/none.md", "src/pkg/a.py", "../outside.md"):
        with pytest.raises(stp.StampError):
            stp.find_note(mini_repo, "vault", bad)


@needs_drift
def test_stamp_takes_the_path_git_prints_and_refuses_politely(mini_repo, capsys):
    assert cli.main(["stamp", "vault/Modules/a.md", "--repo", str(mini_repo)]) == 0
    assert "stamped Modules/a.md" in capsys.readouterr().out
    assert cli.main(["stamp", "vault/Modules/none.md", "--repo", str(mini_repo)]) == 2
    assert "no note called" in capsys.readouterr().err


@needs_drift
def test_verify_fails_when_it_could_not_check(mini_repo, monkeypatch, capsys):
    stp.stamp(mini_repo, "vault", "Modules/a.md", by="test")
    argv = ["verify", "--repo", str(mini_repo)]
    assert cli.main(argv) == 0

    def missing(_repo):
        raise drift_io.DriftMissing("drift not found")
    monkeypatch.setattr(drift_io, "binary", missing)
    capsys.readouterr()
    for args in (argv, [*argv, "--json"]):
        assert cli.main(args) == 2  # it passed before 0.2.3: a CI job without drift checked nothing, and was green
        out, err = capsys.readouterr()  # and until 0.6 it printed a summary first, of notes that were all `unknown`
        assert out == "" and err == "asbuilt verify: nothing was checked (drift not found)\n"


@needs_drift
def test_the_gate_sees_a_renamed_file(ts_repo, monkeypatch, capsys):
    stp.stamp(ts_repo, "vault", "Modules/components.md", by="test")
    _git(ts_repo, "add", "-A"); _git(ts_repo, "commit", "-qm", "stamp")
    _git(ts_repo, "mv", "src/components/Footer.tsx", "src/components/SiteFooter.tsx")
    monkeypatch.chdir(ts_repo)
    assert pre_commit.main() == 1  # the note names `@/components/Footer`, which is gone
    out = capsys.readouterr().out
    assert "asbuilt ack Modules/components.md -m" in out  # a command that works as printed


@needs_drift
def test_no_heads_up_for_a_note_edited_with_its_code(mini_repo, monkeypatch, capsys):
    stp.stamp(mini_repo, "vault", "Modules/a.md", by="test")
    _git(mini_repo, "add", "-A"); _git(mini_repo, "commit", "-qm", "stamp")
    monkeypatch.chdir(mini_repo)
    monkeypatch.setattr(stop_heads_up, "read_input", dict)
    code, note = mini_repo / "src/pkg/a.py", mini_repo / "vault/Modules/a.md"
    code.write_text(code.read_text().replace("return x", "return x + 1"))
    assert stop_heads_up.main() == 0
    said = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "Modules/a.md" in said
    note.write_text(note.read_text() + "`baz` adds one.\n")
    assert stop_heads_up.main() == 0 and capsys.readouterr().out == ""
    assert "the commit that contains the edit stamps it" in au.summary_lines(au.affected(mini_repo, "vault"))[0]


def test_coverage_shows_whole_note_names(mini_repo, capsys):
    long = "Concepts/" + "a-rather-long-note-name-" * 4 + ".md"
    (mini_repo / "vault" / long).write_text("# X\n")
    assert cli.main(["coverage", "--repo", str(mini_repo)]) == 0
    assert long in capsys.readouterr().out
