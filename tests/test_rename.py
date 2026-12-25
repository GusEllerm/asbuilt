"""What an older version left behind, and what got damaged, is refused and never passed over (0.6).

The tool was called livedocs until 0.3, and its records had other formats until 0.5. asbuilt 0.5.1 is the last version that reads
those, so whatever finds one says how to run that. Two old things are read for good: `livedocs: snapshot` in a note, and `.livedocs/` as
a folder that holds no notes.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from asbuilt import audit as au, checker as ck, cli, config, drift_io, githook, install, scaffold, stamps as st
from asbuilt.hooks import pre_commit, read_gate, stop_heads_up
from _helpers import STAMPS, V, _commit, _git, _state, _sub, _verify

BRIDGE = "uvx 'asbuilt==0.5.1' "
ALL = f"{BRIDGE}init && {BRIDGE}compact && {BRIDGE}rebind"


# --- what is refused, and by what ---

def _line(repo: Path, change) -> None:
    """Change the stamp of B, the note that the commands below don't ask about."""
    p = repo / STAMPS
    lines = p.read_text().splitlines()
    i = next(i for i, l in enumerate(lines) if '"note":"B.md"' in l)
    lines[i] = change(lines[i])
    p.write_text("\n".join(lines) + "\n")


def _stamp(repo: Path, change) -> None:
    def rewrite(line: str) -> str:
        d = json.loads(line)
        return json.dumps(change(d) or d, separators=(",", ":"))
    _line(repo, rewrite)


def _v2(d: dict) -> None:
    d["v"] = 2


def _v1(d: dict) -> dict:
    """The first format, before secret scanners took its hashes for tokens. It didn't always say which it was."""
    bindings = {t: {"sig": b["fp"].removeprefix("drift:"), "deco": "", "qualnames": b["qualnames"],
                    "members": {q: h.removeprefix("py3:") for q, h in b["members"]}} for t, b in d["bindings"].items()}
    return {k: v for k, v in d.items() if k != "v"} | {"bindings": bindings}


def _members(tag: str):
    def change(d: dict) -> None:
        for b in d["bindings"].values():
            b["members"] = [[q, tag + h.removeprefix("py3:")] for q, h in b["members"]]
    return change


def _late(repo: Path) -> None:
    """A branch from before the move, merged after it."""
    (repo / V / ".livedocs").mkdir()
    (repo / V / ".livedocs/stamps.jsonl").write_bytes((repo / STAMPS).read_bytes())


def _setting(value: object):
    return lambda repo: (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "file_anchors": value}))


REFUSED = {
    "the settings are in the old folder": (lambda r: (r / ".asbuilt").rename(r / ".livedocs"), ".livedocs/config.json is from livedocs", ALL),
    "both folders have settings": (lambda r: ((r / ".livedocs").mkdir(), (r / ".livedocs/config.json").write_text("{}")),
                                   ".livedocs/config.json is from livedocs", "Write into it what you still need from the old one, and delete the old one"),
    "the stamps are in the old folder": (lambda r: (r / V / ".asbuilt").rename(r / V / ".livedocs"), "vault/.livedocs/stamps.jsonl is from livedocs", ALL),
    "a late merge brought stamps to the old folder": (_late, "vault/.livedocs/stamps.jsonl is from livedocs", ALL),
    "a stamp in format 2": (lambda r: _stamp(r, _v2), "the format from before asbuilt 0.5 (of B.md)", f"{BRIDGE}compact && {BRIDGE}rebind"),
    "a stamp in format 1": (lambda r: _stamp(r, _v1), "the format from before asbuilt 0.5 (of B.md)", f"{BRIDGE}compact"),
    "a hash of 0.2": (lambda r: _stamp(r, _members("py2:")), "the stamp of B.md in stamps.jsonl has hashes from before asbuilt 0.5 (of bar)", f"{BRIDGE}compact && {BRIDGE}rebind"),
    "a hash of 0.1": (lambda r: _stamp(r, _members("ast:")), "the stamp of B.md in stamps.jsonl has hashes from before asbuilt 0.5 (of bar)", f"{BRIDGE}ack <note>"),
    "a hash without a tag": (lambda r: _stamp(r, _members("")), "the stamp of B.md in stamps.jsonl has hashes from before asbuilt 0.5 (of bar)", f"{BRIDGE}rebind"),
    "file_anchors is true": (_setting(True), '"file_anchors" in config.json', '"path_anchors": "file"'),
    "file_anchors is false": (_setting(False), '"file_anchors" in config.json', "Delete it"),
    "a stamp that was cut off": (lambda r: _line(r, lambda l: l[:len(l) // 2]), "the stamp of B.md in stamps.jsonl is damaged", "`asbuilt ack`"),
}
SETTINGS = {"the settings are in the old folder", "both folders have settings", "file_anchors is true", "file_anchors is false"}


def _files(repo: Path) -> dict[str, bytes]:
    return {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*") if p.is_file() and ".git/" not in p.as_posix()}


@pytest.mark.parametrize("state", REFUSED)
def test_nothing_goes_by_records_that_it_cannot_read(repo, state, capsys):
    """Read as if they weren't there, all of these passed: a commit was let through, or `init` began the vault anew beside its records."""
    make, names_it, remedy = REFUSED[state]
    make(repo)
    before = _files(repo)
    in_v = ["--vault", V]
    commands = [["verify", *in_v], ["verify"], ["check", "A.md", *in_v], ["ack", "A.md", "-m", "why", *in_v], ["stamp", "A.md", *in_v], ["rebind", *in_v],
                ["compact", *in_v], ["affected", *in_v], ["init", *in_v], ["init", *in_v, "--dry-run"], ["new-vault", V]]
    for command in commands + ([["brief", "foo", *in_v]] if state in SETTINGS else []):
        assert cli.main(command) == 2, command
        r = capsys.readouterr()
        assert names_it in r.err and remedy in r.err, command

    if state not in SETTINGS:  # the rest of a brief is worth having
        for command in (["brief", *in_v], ["brief", "foo", *in_v]):
            assert cli.main(command) == 0
            unchecked = next(l for l in capsys.readouterr().out.splitlines() if "Not checked: " in l)
            assert names_it in unchecked and remedy in unchecked

    _git(repo, "add", "-A")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")  # A waits on this
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1
    said = capsys.readouterr().out
    assert "Commit blocked" in said and names_it in said and remedy in said
    _sub(repo, "src/pkg/a.py", "return x + 1", "return x")
    assert _files(repo) == before


def test_a_stamp_that_lost_its_middle_stops_whatever_needs_it(repo, capsys):
    """It begins and ends as a stamp does, so only parsing it shows that something is missing. Whoever asks about A alone needn't care."""
    _line(repo, lambda l: l.replace('"stamped":', '"was":'))
    says = "the stamp of B.md in stamps.jsonl is damaged"
    for command in (["verify"], ["check", "B.md"], ["ack", "B.md", "-m", "why"], ["rebind"], ["compact"], ["init"], ["init", "--dry-run"]):
        assert cli.main([*command, "--vault", V]) == 2 and says in capsys.readouterr().err, command
    assert cli.main(["new-vault", V]) == 2 and says in capsys.readouterr().err
    assert cli.main(["brief", "--vault", V]) == 0 and says in capsys.readouterr().out
    assert cli.main(["check", "A.md", "--vault", V]) == 0
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1 and says in capsys.readouterr().out


@pytest.mark.parametrize("where", [".asbuilt", f"{V}/.asbuilt"])
def test_the_gate_looks_for_the_old_folder_in_the_commit_too(repo, where, capsys):
    """Moved here and still staged there: the commit would leave its settings, or its stamps, where nothing reads them. `init` has nothing
    against that, because it comes between a move and its `git add`."""
    old = where.replace(".asbuilt", ".livedocs")
    _git(repo, "mv", where, old)
    _git(repo, "commit", "-qm", "as livedocs left it")
    (repo / old).rename(repo / where)
    (repo / "other.txt").write_text("x")
    _git(repo, "add", "other.txt")
    assert pre_commit.main() == 1
    said = capsys.readouterr().out
    assert f"{old.removeprefix('docs/')}/" in said and "git still has it" in said and "`git add -A`" in said
    assert cli.main(["init", "--vault", V]) == 0
    _commit(repo)
    assert _verify("--vault", V) == 0


@pytest.mark.parametrize("where, what", [(".asbuilt", "the settings are in the old folder"), (f"{V}/.asbuilt", "the stamps are in the old folder")])
def test_records_that_a_sparse_checkout_leaves_out_are_found(repo, where, what, capsys):
    """There is nothing to stage there, and 0.5.1 can't move what isn't in the checkout."""
    REFUSED[what][0](repo)
    (repo / "other").mkdir()
    (repo / "other/x.txt").write_text("x")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "as livedocs left it")
    _git(repo, "sparse-checkout", "set", "src", "other", "docs" if where == ".asbuilt" else ".asbuilt")
    old = repo / where.replace(".asbuilt", ".livedocs")
    assert not old.exists()
    before = _files(repo)
    assert cli.main(["init", "--vault", V]) == 2
    said = capsys.readouterr().err
    assert _files(repo) == before and ("git still has it" in said or "no folder docs/vault" in said)
    (repo / "other/x.txt").write_text("y")
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1
    said = capsys.readouterr().out
    assert "git still has it" in said and "`git sparse-checkout disable`" in said and ALL in said


@pytest.mark.parametrize("where, what", [(".asbuilt", "the settings are in the old folder"), (f"{V}/.asbuilt", "the stamps are in the old folder")])
def test_whatever_reads_a_sparse_checkout_says_that_the_records_are_not_in_it(repo, where, what, capsys):
    """It works on a copy that has all of the files, and spoke as if the checkout had them: move them with 0.5.1, which can't see them."""
    REFUSED[what][0](repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "as livedocs left it")
    old = where.replace(".asbuilt", ".livedocs")
    _git(repo, "sparse-checkout", "set", "--no-cone", "/*", f"!/{old}/")
    assert not (repo / old).exists() and (repo / V / "A.md").exists()
    for command in (["verify"], ["check", "A.md"], ["ack"], ["ack", "A.md", "-m", "why"], ["affected"], ["coverage"], ["brief"]):
        goes_on = command == ["brief"] and what not in SETTINGS  # the rest of it is worth having
        assert cli.main([*command, "--vault", V]) == (0 if goes_on else 2), command
        out, err = capsys.readouterr()
        said = next(l for l in out.splitlines() if "Not checked: " in l) if goes_on else err
        assert "git still has it" in said and "`git sparse-checkout disable`" in said and ALL in said, command


def test_settings_of_livedocs_that_only_git_has_are_named_without_being_told_the_vault(repo, capsys):
    """In a sparse checkout, or deleted and not staged. It said that nothing here has settings, which `init` was to write."""
    REFUSED["the settings are in the old folder"][0](repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "as livedocs left it")
    (repo / ".livedocs/config.json").unlink()
    for sparse in (False, True):
        if sparse:
            _git(repo, "checkout", "--", ".")
            _git(repo, "sparse-checkout", "set", "src", "docs")
        assert not (repo / ".livedocs/config.json").exists()
        for command in (["verify"], ["check", "A.md"], ["ack"], ["brief"], ["init"]):
            assert cli.main(command) == 2, command
            said = capsys.readouterr().err
            assert ".livedocs/config.json isn't in this checkout, but git still has it" in said and ALL in said, command


@pytest.mark.unit
def test_the_way_up_from_old_hashes_has_all_its_steps():
    """It said to edit a note that is wrong, and to ack the others. The edit alone leaves the old hashes there, so the commit was blocked
    with the same words again."""
    old = st.Stamp("B.md", "sha256:0", {"a.py#bar": st.Binding("1", members={"bar": "py2:1"})}, {}, [], "2026-01-01T00:00:00Z", "t", st.UPDATE)
    with pytest.raises(st.Unreadable) as e:
        st.Stamp.from_json(old.to_json())
    steps = [f"{BRIDGE}compact && {BRIDGE}rebind", "Correct those that are wrong and `git add` them", "corrected or not", f'{BRIDGE}ack <note> -m "<why>"',
             "the first two commands again, until they name none", "and commit"]
    at = [str(e.value).index(step) for step in steps]
    assert at == sorted(at)


@pytest.mark.parametrize("where", [".asbuilt", f"{V}/.asbuilt"])
def test_a_link_between_the_two_folders_is_not_for_0_5_1(repo, where, capsys):
    """It joins what is in both, and then deletes the old one, which is the only one."""
    for link, folder in ((where.replace(".asbuilt", ".livedocs"), where), (where, where.replace(".asbuilt", ".livedocs"))):
        if folder != where:
            (repo / where).rename(repo / folder)
        (repo / link).symlink_to((repo / folder).name)
        assert _verify("--vault", V) == 2
        said = capsys.readouterr().err
        assert "are the same file, by a link. Delete the link" in said and "0.5.1" not in said
        (repo / link).unlink()


def _agent_hooks(repo: Path, monkeypatch, capsys) -> list[str]:
    """What the two say to an agent that changed the code of A, and then reads A."""
    (repo / "src/pkg/a.py").write_text("def foo(x): ...\n")
    said = []
    for hook, asks in ((stop_heads_up, {}), (read_gate, {"tool_input": {"file_path": str(repo / V / "A.md")}})):
        monkeypatch.setattr(hook, "read_input", lambda asks=asks: {"cwd": str(repo), **asks})
        assert hook.main() == 0
        out = capsys.readouterr().out
        said.append(json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else "")
    return said


@pytest.mark.parametrize("state", ["the settings are in the old folder", "a hash of 0.1"])
def test_the_agents_hooks_say_all_of_it(repo, state, monkeypatch, capsys):
    """Taken for a project without a vault, they would say nothing. And a message that is cut short ends before the command."""
    make, names_it, remedy = REFUSED[state]
    make(repo)
    for said in _agent_hooks(repo, monkeypatch, capsys):
        assert names_it in said and remedy in said and said.endswith("Treat any vault note you read as UNVERIFIED.")


@pytest.mark.parametrize("named", [False, True], ids=["", "ASBUILT_VAULT"])
@pytest.mark.parametrize("old", [True, False], ids=[".livedocs", ".asbuilt"])
def test_the_agents_hooks_know_settings_that_a_sparse_checkout_leaves_out(repo, old, named, monkeypatch, capsys):
    """Without them it looked like a project that has no vault, so both said nothing."""
    if old:
        REFUSED["the settings are in the old folder"][0](repo)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "as livedocs left it")
    if named:
        monkeypatch.setenv("ASBUILT_VAULT", V)
    _git(repo, "sparse-checkout", "set", "src", "docs")
    assert not (repo / ".asbuilt").exists() and not (repo / ".livedocs").exists()
    for said in _agent_hooks(repo, monkeypatch, capsys):
        if old:
            assert "git still has it" in said and "`git sparse-checkout disable`" in said and ALL in said
            assert said.endswith("Treat any vault note you read as UNVERIFIED.")
        else:
            assert "A" in said and "CHANGED" in said and "git still has it" not in said


def test_the_agents_hooks_work_between_the_move_and_its_git_add(repo, monkeypatch, capsys):
    """0.5.1 has moved the settings, and git still has the old ones. The new ones are here, so nothing is missing."""
    _git(repo, "mv", ".asbuilt", ".livedocs")
    _git(repo, "commit", "-qm", "as livedocs left it")
    (repo / ".livedocs").rename(repo / ".asbuilt")
    for said in _agent_hooks(repo, monkeypatch, capsys):
        assert "CHANGED" in said and "git still has it" not in said


def test_an_old_variable_that_names_the_vault_does_not_go_unheard(repo, monkeypatch, capsys):
    (repo / ".asbuilt/config.json").unlink()
    (repo / "drift.lock").unlink()
    _git(repo, "add", "-A")
    assert pre_commit.main() == 0  # no vault here, as far as anybody said
    monkeypatch.setenv("LIVEDOCS_VAULT", V)
    assert pre_commit.main() == 1 and "Call it ASBUILT_VAULT" in capsys.readouterr().out
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/other"}')  # which would be checked in its place
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1 and "Call it ASBUILT_VAULT" in capsys.readouterr().out
    for outside in ("../elsewhere", str(repo.parent)):  # which can't be a vault, but the variable is what to change
        monkeypatch.setenv("LIVEDOCS_VAULT", outside)
        assert pre_commit.main() == 1 and "LIVEDOCS_VAULT is no longer read" in capsys.readouterr().out
    monkeypatch.setenv("LIVEDOCS_VAULT", "docs/other/")  # it says nothing new
    assert pre_commit.main() == 0
    monkeypatch.setenv("LIVEDOCS_VAULT", V)
    monkeypatch.setenv("ASBUILT_VAULT", V)
    assert pre_commit.main() == 1 and "ASBUILT_VAULT" not in capsys.readouterr().out  # the notes lost their records with that commit


def test_a_note_that_is_not_utf_8_is_named(repo, capsys):
    note = repo / V / "B.md"
    note.write_bytes(note.read_bytes() + b"caf\xe9\n")
    for command in (["verify"], ["check", "B.md"], ["stamp", "B.md"], ["rebind"]):
        assert cli.main([*command, "--vault", V]) == 2, command
        err = capsys.readouterr().err
        assert "B.md is not UTF-8 text (byte 22)" in err and "Save it as UTF-8" in err, command
    assert cli.main(["brief", "--vault", V]) == 0
    assert any("Not checked: " in l and "B.md is not UTF-8" in l for l in capsys.readouterr().out.splitlines())
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1 and "B.md is not UTF-8" in capsys.readouterr().out
    assert cli.main(["ack", "B.md", "-m", "why", "--vault", V]) == 2 and "B.md is not UTF-8" in capsys.readouterr().err
    assert cli.main(["check", "A.md", "--vault", V]) == 0  # nothing is wrong with that one
    assert cli.main(["init", "--vault", V]) == 0 and cli.main(["new-vault", V]) == 0  # they set up, and say nothing about any note


def test_a_note_that_is_not_utf_8_and_has_two_stamps_is_named(repo, capsys):
    """As a merge leaves it. Which of the two goes for the text can't be said without reading it."""
    p = repo / STAMPS
    line = next(l for l in p.read_text().splitlines() if '"note":"B.md"' in l)
    p.write_text(p.read_text() + "\n" + line.replace('"note_hash":"sha256:', '"note_hash":"sha256:0') + "\n")
    note = repo / V / "B.md"
    note.write_bytes(note.read_bytes() + b"caf\xe9\n")
    for command in (["verify"], ["compact"], ["affected"]):
        assert cli.main([*command, "--vault", V]) == 2, command
        assert "B.md is not UTF-8 text" in capsys.readouterr().err


# --- what is not refused ---

def test_an_old_folder_without_records_says_nothing(repo, capsys):
    """Git moves what it tracks. In every other clone the old folder stays, with the cache in it."""
    for folder in (repo / ".livedocs", repo / V / ".livedocs"):
        folder.mkdir()
        assert _verify("--vault", V) == 0
        (folder / "cache").mkdir()
        (folder / "cache/write.lock").write_text("")
        assert _verify("--vault", V) == 0
    assert cli.main(["init", "--vault", V]) == 0 and cli.main(["brief", "--vault", V]) == 0
    assert "Not checked" not in capsys.readouterr().out


def test_a_stamp_may_say_what_an_old_one_says(repo):
    """`ast:` is what the hash of a decorator starts with, for good. And a list of words can look like a name and its bare hash."""
    code = repo / "src/pkg/a.py"
    code.write_text("import functools\n\n\n@functools.cache\n" + code.read_text())
    (repo / V / "A.md").write_text("# A\n\nUses `foo()`.\n\nMore.\n")
    _commit(repo)
    assert re.search(r'"note":"A.md".*"deco":"ast:[0-9a-f]{16}"', (repo / STAMPS).read_text())
    _stamp(repo, lambda d: d | {"unresolved": ["name", "add"], "dangling": ["py2:x", "ast:x"], "reason": '["name","4455"]'})
    assert _state(repo).state == _state(repo, "B.md").state == ck.FRESH and _verify("--vault", V) == 0


@pytest.mark.unit
def test_a_dated_record_stays_one_by_its_old_key(tmp_path):
    """In the notes themselves, which nobody has to edit for a new name."""
    for key in ("asbuilt", "livedocs"):
        assert config.is_snapshot(tmp_path, "Log.md", f"---\n{key}: snapshot\n---\n# Log\n")
    assert not config.is_snapshot(tmp_path, "Log.md", "---\nother: snapshot\n---\n# Log\n")


def test_no_note_lives_in_the_old_folder(repo):
    assert config.in_hidden(".livedocs/A.md") and not config.in_hidden("livedocs/A.md")
    (repo / V / ".livedocs").mkdir()
    (repo / V / ".livedocs/Note.md").write_text("# Note\n\n`foo()`\n")
    (repo / V / "Sessions").mkdir()
    (repo / V / "Sessions/Log.md").write_text("---\nlivedocs: snapshot\n---\n# Log\n\nWe changed `foo()`.\n")
    _commit(repo)
    assert {r.note: r.state for r in au.verify(repo, V)} == {"A.md": ck.FRESH, "B.md": ck.FRESH, "Sessions/Log.md": ck.SNAPSHOT}


def test_the_stamps_that_0_5_1_brought_up_to_date_are_known_before_they_are_committed(repo):
    """The last commit still has them in their old format. They aren't new for that: an ack that nobody reviewed is something else."""
    _stamp(repo, _v1)
    _git(repo, "commit", "-qam", "as 0.1 left it", "--no-verify")
    _git(repo, "checkout", "-q", "HEAD~1", "--", STAMPS)  # what `compact` and `rebind` make of it
    s = st.load(repo / V).latest("B.md")
    assert (s.note, s.stamped, s.by, s.reason) in st.committed(repo, V)
    _commit(repo)
    assert _verify("--vault", V) == 0


# --- the old name is gone ---

def test_only_the_new_name_can_be_called():
    root = Path(__file__).resolve().parents[1]
    assert tomllib.loads((root / "pyproject.toml").read_text())["project"]["scripts"] == {"asbuilt": "asbuilt.cli:main"}
    hooks = root / ".pre-commit-hooks.yaml"
    if hooks.exists():  # the sdist has none
        assert re.findall(r"^- id: (.+)$", hooks.read_text(), re.M) == ["asbuilt-gate"]


def test_old_names_for_where_drift_is_are_not_read(tmp_path, monkeypatch):
    def drift(name: str) -> str:
        exe = tmp_path / name
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        return str(exe)
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path), *a], check=True)
    git("init", "-q")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LIVEDOCS_DRIFT", drift("old"))
    git("config", "livedocs.drift", drift("old"))
    monkeypatch.setattr(drift_io, "_DIRS", ())
    with pytest.raises(drift_io.DriftMissing):
        drift_io.binary(tmp_path)
    drift_io._git_setting.cache_clear()
    git("config", "asbuilt.drift", drift("mine"))
    assert drift_io.binary(tmp_path) == str(tmp_path / "mine")
    monkeypatch.setenv("ASBUILT_DRIFT", drift("this"))
    assert drift_io.binary(tmp_path) == str(tmp_path / "this")


def test_a_new_vault_uses_only_the_new_name(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    scaffold.new_vault(tmp_path, "docs/vault")
    texts = {p.relative_to(tmp_path).as_posix(): p.read_text() for p in tmp_path.rglob("*")
             if p.is_file() and ".git/" not in p.relative_to(tmp_path).as_posix()}
    assert [n for n, t in texts.items() if "livedocs" in n + t.lower()] == []


@pytest.mark.unit
@pytest.mark.parametrize("hook", [
    "livedocs hook pre-commit\n",
    'L=$(command -v livedocs || echo ~/.local/bin/livedocs)\n"$L" hook pre-commit || exit $?\n',  # what 0.2 wrote
    'L=/home/me/asbuilt/.venv/bin/livedocs\n"$L" hook pre-commit\n',
    "/home/me/asbuilt/.venv/bin/livedocs hook pre-commit\n",
    'L=/home/me/asbuilt.git/.venv/bin/livedocs\n"$L" hook pre-commit\n',
    'L=$(git config --get livedocs.launcher)\n"$L" hook pre-commit\n',
    'L=$(command -v livedocs)  # not asbuilt yet\n"$L" hook pre-commit  # asbuilt hook pre-commit\n',
])
def test_a_hook_that_runs_livedocs_is_not_the_gate(hook):
    """There is no such command any more, or an old one that is still installed looks where nothing is."""
    text, why = githook.hook_text("#!/bin/sh\n" + hook)
    assert not githook.runs_gate(hook) and text is None
    assert "NOT ACTIVE" in why and f"{BRIDGE}init" in why and githook.HOOK_LINE in why


@pytest.mark.unit
@pytest.mark.parametrize("launcher", ["asbuilt", "/home/me/asbuilt.git/.venv/bin/asbuilt", "/c/Tools/asbuilt.exe", "$(git config --get asbuilt.launcher)"])
def test_a_hook_that_runs_asbuilt_by_any_path_is_the_gate(launcher):
    assert githook.runs_gate(f'L={launcher}\n"$L" hook pre-commit || exit $?\n')
    assert "." in launcher.rsplit("/")[-1] or githook.runs_gate(f"{launcher} hook pre-commit\n")


def test_init_takes_away_the_claude_hooks_that_older_versions_wrote(tmp_path):
    """They would call a command that is gone, or write the log that nobody reads now, after every command an agent runs."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    p = tmp_path / ".claude/settings.local.json"
    p.parent.mkdir()
    entry = lambda command: {"hooks": [{"type": "command", "command": command}]}
    old = "L=$(command -v livedocs || true); \"$L\" hook %s || printf '%%s' 'LIVE-DOCS: x'"
    p.write_text(json.dumps({"hooks": {"Stop": [entry(old % "stop")], "PostToolUse": [entry(old % "bypass-log"), entry("say done")]}}))
    install.install_claude(tmp_path)
    hooks = json.loads(p.read_text())["hooks"]
    assert hooks["PostToolUse"] == [entry("say done")] and "livedocs" not in p.read_text() and "bypass-log" not in p.read_text()
    assert len(hooks["Stop"]) == 1 and install._ours(json.loads(p.read_text())) == {"stop"}
