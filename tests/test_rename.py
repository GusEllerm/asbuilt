"""P40: the tool was called livedocs until 0.3. A project set up then keeps working as it is, and `init`
moves it without losing anything."""

import json
import shutil
import subprocess
import sys

import pytest

from asbuilt import affected as af, check as ck, cli, config, drift_io, githook, install, names, scaffold, stamp as stp, stamps as st
from asbuilt.hooks import pre_commit
from test_brief import BLOCK_0_2

needs_drift = pytest.mark.skipif(shutil.which("drift") is None, reason="drift not installed")
NOTE = "Modules/a.md"


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def old_repo(mini_repo):
    """mini_repo as livedocs 0.2 left it: its folders, frontmatter key, hook, settings and AGENTS block."""
    (mini_repo / ".asbuilt").rename(mini_repo / ".livedocs")
    log = mini_repo / "vault/Sessions/log.md"
    log.write_text(log.read_text().replace("asbuilt: snapshot", "livedocs: snapshot"))
    (mini_repo / "vault/.livedocs").mkdir()
    (mini_repo / "vault/.livedocs/.gitignore").write_text("cache/\n")
    (mini_repo / ".githooks").mkdir()
    hook = mini_repo / ".githooks/pre-commit"
    hook.write_text("#!/bin/sh\n" + githook._EARLIER[0])
    hook.chmod(0o755)
    (mini_repo / ".claude").mkdir()
    (mini_repo / ".claude/settings.local.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [
        {"type": "command", "command": "L=$(command -v livedocs || true); \"$L\" hook stop || printf '%s' 'LIVE-DOCS: x'"}]}]}}))
    block = install.AGENTS_BLOCK.format(vault="vault").replace("asbuilt", "livedocs")
    (mini_repo / "AGENTS.md").write_text("# Rules\n" + block + "\n## Mine\n\nlivedocs is great.\n")
    (mini_repo / ".gitattributes").write_text("vault/.livedocs/stamps.jsonl merge=union\n")
    _git(mini_repo, "config", "core.hooksPath", ".githooks")
    return mini_repo


def _commit(repo, msg):
    _git(repo, "add", "-A")
    _git(repo, "-c", "core.hooksPath=/dev/null", "commit", "-qm", msg)


@needs_drift
def test_an_old_project_works_without_moving(old_repo, monkeypatch):
    monkeypatch.chdir(old_repo)
    assert config.load(old_repo)["vault"] == "vault" and config.is_snapshot(old_repo, "Sessions/log.md", (old_repo / "vault/Sessions/log.md").read_text())
    stp.stamp(old_repo, "vault", NOTE, by="test")
    _commit(old_repo, "stamps")
    code = old_repo / "src/pkg/a.py"
    code.write_text(code.read_text().replace("return x", "return x + 1"))
    _git(old_repo, "add", "-A")
    assert pre_commit.main() == 1
    note = old_repo / "vault" / NOTE
    note.write_text(note.read_text() + "`baz` adds one.\n")
    _git(old_repo, "add", "-A")
    assert pre_commit.main() == 0
    assert "vault/.livedocs/stamps.jsonl" in _git(old_repo, "diff", "--cached", "--name-only")
    assert not list(old_repo.rglob(".asbuilt"))  # nothing moved behind the project's back


@needs_drift
def test_init_moves_an_old_project_and_every_note_keeps_its_state(old_repo, monkeypatch, capsys):
    for n in (NOTE, "Concepts/idea.md", "Sessions/log.md"):
        stp.stamp(old_repo, "vault", n, by="test")
    (old_repo / "vault/.livedocs/cache").mkdir(exist_ok=True)
    (old_repo / "vault/.livedocs/cache/precommit.jsonl").write_text("{}\n")
    _commit(old_repo, "stamps")
    before = {r.note: r.state for r in af.verify(old_repo, "vault")}
    stamps = st.stamps_path(old_repo / "vault").read_bytes()

    assert cli.main(["init", "--vault", "vault", "--repo", str(old_repo), "--dry-run"]) == 0
    said = capsys.readouterr().out
    assert _git(old_repo, "status", "--porcelain") == ""
    assert cli.main(["init", "--vault", "vault", "--repo", str(old_repo)]) == 0
    out = capsys.readouterr().out
    assert "move .livedocs/ to .asbuilt/" in out and "move vault/.livedocs/ to vault/.asbuilt/" in out
    assert "CHECK these files" in out and ".gitattributes" in out  # the project's own merge rule names the old path
    assert [l.removeprefix("would ") for l in said.splitlines()] == [l for l in out.splitlines() if l.startswith(("move", "create", "update", "set", "keep", "CHECK"))]

    assert not list(old_repo.rglob(".livedocs"))
    assert st.stamps_path(old_repo / "vault").read_bytes() == stamps
    assert (old_repo / "vault/.asbuilt/cache/precommit.jsonl").exists()
    assert (old_repo / ".githooks/pre-commit").read_text() == githook.PRE_COMMIT
    cmds = [h["command"] for g in json.loads((old_repo / ".claude/settings.local.json").read_text())["hooks"]["Stop"] for h in g["hooks"]]
    assert len(cmds) == 1 and "asbuilt" in cmds[0] and "livedocs" not in cmds[0]
    agents = (old_repo / "AGENTS.md").read_text()
    assert install.AGENTS_BLOCK.format(vault="vault") in agents and agents.endswith("## Mine\n\nlivedocs is great.\n")

    _git(old_repo, "add", "-A")
    monkeypatch.chdir(old_repo)
    assert pre_commit.main() == 0
    assert {r.note: r.state for r in af.verify(old_repo, "vault")} == before == {
        NOTE: ck.FRESH, "Concepts/idea.md": ck.FRESH, "Sessions/log.md": ck.SNAPSHOT}
    _commit(old_repo, "asbuilt")
    capsys.readouterr()
    assert cli.main(["init", "--vault", "vault", "--repo", str(old_repo)]) == 0
    assert "nothing to change" in capsys.readouterr().out


@needs_drift
def test_moving_asks_about_no_note_that_bound_the_settings_by_mistake(old_repo, monkeypatch, capsys):
    s = stp.stamp(old_repo, "vault", NOTE, by="test").stamp
    s.bindings[".livedocs/config.json"] = next(iter(s.bindings.values()))  # what 0.2 took a bare `config.json` for
    s.mentions[".livedocs/config.json"] = [["config.json", 3]]
    st.put(old_repo / "vault", s)
    with (old_repo / "drift.lock").open("a") as f:
        f.write(f'\n[[bindings]]\ndoc = "vault/{NOTE}"\ntarget = ".livedocs/config.json"\nsig = "b346b2b146c7c63e"\n')
    code = old_repo / "src/pkg/a.py"
    code.write_text(code.read_text().replace("return x", "return x + 1"))
    _commit(old_repo, "the note waits on this")
    assert [r.state for r in af.verify(old_repo, "vault") if r.note == NOTE] == [ck.CHANGED]
    assert cli.main(["init", "--vault", "vault", "--repo", str(old_repo)]) == 0
    _git(old_repo, "add", "-A")
    monkeypatch.chdir(old_repo)
    capsys.readouterr()
    assert pre_commit.main() == 0, capsys.readouterr().out


@needs_drift
def test_the_gate_wants_the_whole_move_staged(old_repo, monkeypatch, capsys):
    stp.stamp(old_repo, "vault", NOTE, by="test")
    _commit(old_repo, "stamps")
    (old_repo / "vault/.livedocs").rename(old_repo / "vault/.asbuilt")  # by hand, not staged
    note = old_repo / "vault" / NOTE
    note.write_text(note.read_text() + "More.\n")
    _git(old_repo, "add", "vault/" + NOTE)
    monkeypatch.chdir(old_repo)
    assert pre_commit.main() == 1 and "not staged" in capsys.readouterr().out


def test_a_leftover_cache_does_not_decide_which_folder_is_in_use(tmp_path):
    assert names.folder(tmp_path).name == ".asbuilt"  # a new project
    (tmp_path / ".livedocs").mkdir()
    (tmp_path / ".livedocs/config.json").write_text("{}")
    (tmp_path / ".asbuilt/cache").mkdir(parents=True)  # an older branch checked out after the move
    assert names.folder(tmp_path).name == ".livedocs"
    (tmp_path / ".asbuilt/config.json").write_text("{}")
    assert names.folder(tmp_path).name == ".asbuilt"


def test_old_environment_and_git_settings_are_still_read(tmp_path, monkeypatch):
    exe = tmp_path / "drift"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    drift_io.binary.cache_clear()
    monkeypatch.setenv("LIVEDOCS_DRIFT", str(exe))
    assert drift_io.binary() == str(exe)
    drift_io.binary.cache_clear()
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _git(tmp_path, "config", "livedocs.drift", "/old")
    assert names.git_setting("drift", tmp_path) == "/old"
    _git(tmp_path, "config", "asbuilt.drift", "/new")
    assert names.git_setting("drift", tmp_path) == "/new"


def test_the_old_command_says_its_new_name_except_to_scripts(mini_repo, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["livedocs", "coverage", "--repo", str(mini_repo)])
    assert cli.main_livedocs() == 0
    r = capsys.readouterr()
    assert "now called asbuilt" in r.err and "asbuilt" not in r.out.splitlines()[0]
    monkeypatch.setattr(sys, "argv", ["livedocs", "signatures", "--cached", "--json", "--repo", str(mini_repo)])
    assert cli.main_livedocs() == 0
    r = capsys.readouterr()
    assert r.err == "" and json.loads(r.out) is not None


def test_the_managed_hook_lets_later_lines_run(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    tool = tmp_path / "bin/asbuilt"
    tool.parent.mkdir()
    hook = tmp_path / "hook"
    hook.write_text(githook.PRE_COMMIT + "echo after\n")
    for code, out in ((0, "ran hook pre-commit\nafter\n"), (3, "ran hook pre-commit\n")):
        tool.write_text(f'#!/bin/sh\necho ran "$@"\nexit {code}\n')
        tool.chmod(0o755)
        r = subprocess.run(["sh", str(hook)], cwd=tmp_path, capture_output=True, text=True, env={"PATH": f"{tool.parent}:/usr/bin:/bin", "HOME": "/none"})
        assert (r.returncode, r.stdout) == (code, out)
    edited = hook.read_text().replace("GUI apps", "Some apps")
    assert githook.hook_text(edited)[0] == hook.read_text()  # an upgrade replaces what is between the markers


def test_a_new_vault_uses_only_the_new_name(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    scaffold.new_vault(tmp_path, "docs/vault")
    texts = {p.relative_to(tmp_path).as_posix(): p.read_text() for p in tmp_path.rglob("*")
             if p.is_file() and ".git/" not in p.relative_to(tmp_path).as_posix()}
    assert [n for n, t in texts.items() if "livedocs" in n + t.lower()] == []


def test_init_names_the_files_that_install_the_old_package(old_repo, capsys):
    """Found moving an adopter: its lock file kept the old tool, which reads a moved project as having no stamps."""
    for name, text in {"requirements-dev.lock": "livedocs==0.2.2 \\\n    --hash=x\n", "ci.yml": "- run: uv tool install --python 3.13 livedocs\n",
                       "pyproject.toml": 'dev = ["livedocs>=0.2,<0.3"]\n', "Makefile": "check:\n\tlivedocs verify\n",
                       "notes.txt": "# to install it, run: uv tool install livedocs\n"}.items():
        (old_repo / name).write_text(text)
    _commit(old_repo, "ci")
    assert cli.main(["init", "--vault", "vault", "--repo", str(old_repo), "--dry-run"]) == 0
    line = next(l for l in capsys.readouterr().out.splitlines() if "install or pin livedocs" in l)
    assert line.endswith(": ci.yml, pyproject.toml, requirements-dev.lock")


@pytest.mark.parametrize("heading", ["", "\n# Other\n", "\n## Mine\n"])
def test_an_upgrade_changes_the_block_and_nothing_this_project_wrote_after_it(tmp_path, heading):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    own = heading + "\nWe pinned livedocs once, in `livedocs-notes.md`; see `docs/vault/Tools.md`.\n"
    p = tmp_path / "AGENTS.md"
    p.write_text("# Rules\n\n" + BLOCK_0_2 + own)
    install.install_agents_block(tmp_path, "docs/vault")
    assert p.read_text() == "# Rules\n" + install.AGENTS_BLOCK.format(vault="docs/vault") + "\n" + own.lstrip("\n")


def test_an_upgrade_reaches_the_instructions_in_both_files(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name in ("AGENTS.md", "CLAUDE.md"):
        (tmp_path / name).write_text(f"# {name}\n\n" + BLOCK_0_2)
    assert install.install_agents_block(tmp_path, "docs/vault") == tmp_path / "AGENTS.md"
    for name in ("AGENTS.md", "CLAUDE.md"):
        assert (tmp_path / name).read_text() == f"# {name}\n" + install.AGENTS_BLOCK.format(vault="docs/vault")
    (tmp_path / "CLAUDE.md").write_text("# Mine\n")  # one file is enough for new instructions
    install.install_agents_block(tmp_path, "docs/vault")
    assert (tmp_path / "CLAUDE.md").read_text() == "# Mine\n"


@pytest.mark.parametrize("block", [BLOCK_0_2, install.AGENTS_BLOCK.format(vault="docs/vault"),
                                   "## Live documentation (asbuilt)\n\nNotes under `docs/vault/` are bound to code. Ours: run `asbuilt brief`.\n"])
def test_the_instructions_name_the_vault_that_is_checked(tmp_path, block):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    p = tmp_path / "AGENTS.md"
    p.write_text("# Rules\n\nOld notes: `docs/vault/`.\n\n" + block)
    install.install_agents_block(tmp_path, "notes")
    head, now = p.read_text().split("## Live documentation (asbuilt)\n")
    assert "`docs/vault/`" in head and "Notes under `notes/` are bound" in now and "docs/vault" not in now


def test_an_edited_block_keeps_its_words_and_gets_the_new_commands(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    p = tmp_path / "AGENTS.md"
    p.write_text("## Live documentation (livedocs)\n\nOur livedocs setup: run `livedocs stamp <note> --ack`, or read `livedocs.md`.\n")
    install.install_agents_block(tmp_path, "vault", w=(w := install.Writer(tmp_path)))
    assert p.read_text() == "## Live documentation (asbuilt)\n\nOur livedocs setup: run `asbuilt stamp <note> --ack`, or read `livedocs.md`.\n"
    assert "asbuilt brief" in w.log[-1]


@needs_drift
def test_an_old_branch_merged_after_the_move_leaves_no_stamps_behind(old_repo, monkeypatch, capsys):
    stp.stamp(old_repo, "vault", NOTE, by="test")
    _commit(old_repo, "stamps")
    main = _git(old_repo, "branch", "--show-current").strip()
    _git(old_repo, "checkout", "-qb", "old")
    stp.stamp(old_repo, "vault", "Concepts/idea.md", by="test")
    _commit(old_repo, "another note")
    theirs = (old_repo / "vault/.livedocs/stamps.jsonl").read_text()
    _git(old_repo, "checkout", "-q", main)
    assert cli.main(["init", "--vault", "vault", "--repo", str(old_repo)]) == 0
    _commit(old_repo, "move")
    monkeypatch.chdir(old_repo)
    # what git leaves when it doesn't see the rename: the other branch's file beside the new folder
    (old_repo / "vault/.livedocs").mkdir(exist_ok=True)
    (old_repo / "vault/.livedocs/stamps.jsonl").write_text(theirs)
    (old_repo / "drift.lock").write_text(_git(old_repo, "show", "old:drift.lock"))
    _git(old_repo, "add", "-A")
    capsys.readouterr()
    assert pre_commit.main() == 1 and "asbuilt init --vault vault" in capsys.readouterr().out
    assert cli.main(["verify", "--repo", str(old_repo)]) == 2 and "asbuilt init" in capsys.readouterr().err
    assert cli.main(["init", "--vault", "vault", "--repo", str(old_repo)]) == 0
    assert not (old_repo / "vault/.livedocs").exists()
    _git(old_repo, "add", "-A")
    assert pre_commit.main() == 0
    assert {r.note: r.state for r in af.verify(old_repo, "vault")} == {NOTE: ck.FRESH, "Concepts/idea.md": ck.FRESH}


@needs_drift
def test_init_finishes_a_move_that_stopped_halfway(old_repo, monkeypatch, capsys):
    """The new folder was there with its .gitignore, so `init` took the move for done, and left the stamps where
    nothing reads them."""
    stp.stamp(old_repo, "vault", NOTE, by="test")
    _commit(old_repo, "stamps")
    (old_repo / "vault/.asbuilt").mkdir()
    (old_repo / "vault/.livedocs/.gitignore").rename(old_repo / "vault/.asbuilt/.gitignore")
    monkeypatch.chdir(old_repo)
    init = ["init", "--vault", "vault", "--repo", str(old_repo)]
    assert cli.main([*init, "--dry-run"]) == 0 and "would move vault/.livedocs/ to vault/.asbuilt/" in capsys.readouterr().out
    assert cli.main(init) == 0
    assert (old_repo / "vault/.asbuilt/stamps.jsonl").exists() and not (old_repo / "vault/.livedocs").exists()
    assert {r.note: r.state for r in af.verify(old_repo, "vault")} == {NOTE: ck.FRESH}
    capsys.readouterr()
    assert cli.main(init) == 0 and "nothing to change" in capsys.readouterr().out


@needs_drift
def test_an_old_vault_that_git_does_not_track_yet_is_no_half_move(old_repo, monkeypatch, capsys):
    assert "vault/.livedocs" not in _git(old_repo, "ls-files")
    note = old_repo / "vault" / NOTE
    note.write_text(note.read_text() + "More.\n")
    _git(old_repo, "add", "vault/" + NOTE)
    monkeypatch.chdir(old_repo)
    assert pre_commit.main() == 0, capsys.readouterr().out
    assert "vault/.livedocs/stamps.jsonl" in _git(old_repo, "diff", "--cached", "--name-only")


def _claude(repo, name):
    p = repo / ".claude" / name
    return sorted(install._ours(json.loads(p.read_text()))) if p.exists() else None


def test_init_keeps_the_claude_hooks_a_project_chose(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    install.install_claude(tmp_path, shared=True)
    install.install_claude(tmp_path)  # a plain re-run, as after an upgrade
    assert _claude(tmp_path, "settings.json") == ["stop"] and _claude(tmp_path, "settings.local.json") is None
    install.install_claude(tmp_path, read_gate=True, bypass_log=True)  # for this machine only
    install.install_claude(tmp_path)
    assert _claude(tmp_path, "settings.json") == ["stop"] and _claude(tmp_path, "settings.local.json") == ["bypass-log", "read-gate"]
    install.install_claude(tmp_path, shared=True)
    assert _claude(tmp_path, "settings.json") == ["bypass-log", "read-gate", "stop"] and _claude(tmp_path, "settings.local.json") == []


@pytest.mark.parametrize("hook, runs", [
    ('livedocs hook pre-commit\n', True),
    ('uv run asbuilt hook pre-commit || exit $?\n', True),
    ('A=$(command -v asbuilt)\nexec "$A" hook pre-commit\n', True),
    ('exec "${ASBUILT:-asbuilt}" hook pre-commit\n', True),
    ('# after livedocs\nB=$(command -v baesian)\n"$B" hook pre-commit\n', False),
    ('echo "livedocs is next door"\nB=other\n"$B" hook pre-commit\n', False),
    ('# livedocs hook pre-commit\nmake lint\n', False),
])
def test_a_hook_that_only_mentions_asbuilt_does_not_run_it(hook, runs):
    text, why = githook.hook_text("#!/bin/sh\n" + hook)
    assert text is None and ("already runs asbuilt" in why) == runs and ("NOT ACTIVE" in why) != runs


def test_another_tools_block_below_ours_stays_as_it_is_to_the_letter(tmp_path):
    """Found moving three adopters: a blank line after Baesian's marker, and its own test compares the block."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    theirs = "<!-- baesian:begin -->\n## Decisions (Baesian)\n\nText.\n<!-- baesian:end -->\n"
    p = tmp_path / "AGENTS.md"
    for block in (BLOCK_0_2, install.AGENTS_BLOCK.format(vault="docs/vault").lstrip("\n")):
        p.write_text("# Rules\n\n" + block + "\n" + theirs)
        install.install_agents_block(tmp_path, "docs/vault")
        assert p.read_text() == "# Rules\n" + ("" if block == BLOCK_0_2 else "\n") + install.AGENTS_BLOCK.format(vault="docs/vault")[
            0 if block == BLOCK_0_2 else 1:] + "\n" + theirs


def _block_0_5_0():
    now = install.AGENTS_BLOCK.format(vault="docs/vault")
    a, b = now.index("A path to a\nPython"), now.index("When you write that")
    was = now[:a] + ("A path to a\nmodule of up to 600 lines binds the whole file, so every change to it asks; a path to a larger one binds only\n"
                     "its default export, and a path to a JSON or TOML file only says that the file exists. ") + now[b:]
    return was, now


@pytest.mark.parametrize("end", ["\n", "\r\n"])
@pytest.mark.parametrize("below", ["", "\n    indented code\n\nMore.\n", "\n## Next\n"])
def test_the_block_of_0_5_0_is_brought_up_to_date(tmp_path, end, below):
    """It said that a path to any module binds the whole file, which a path to a Python file doesn't."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    was, now = _block_0_5_0()
    (tmp_path / "AGENTS.md").write_bytes(("# Rules\n" + was + below).replace("\n", end).encode())
    install.install_agents_block(tmp_path, "docs/vault")
    assert (tmp_path / "AGENTS.md").read_bytes().decode() == ("# Rules\n" + now + below).replace("\n", end)


def test_init_says_that_an_edited_block_is_wrong_about_python(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    text = "# Rules\n" + _block_0_5_0()[0].replace("nothing else to run", "that is all")
    (tmp_path / "AGENTS.md").write_text(text)
    w = install.Writer(tmp_path)
    install.install_agents_block(tmp_path, "docs/vault", w=w)
    assert (tmp_path / "AGENTS.md").read_text() == text
    assert any(l.startswith("CHECK AGENTS.md") and "A path to a Python file binds nothing by itself" in l for l in w.log)


def test_init_names_the_code_that_builds_the_old_paths_or_imports_the_old_package(old_repo, capsys):
    (old_repo / "check.py").write_text('import json\nfrom livedocs import drift_io\nCFG = ROOT / ".livedocs" / "config.json"\n')
    (old_repo / "dist.py").write_text('v = importlib.metadata.version("livedocs")\n')
    (old_repo / "other.py").write_text("import livedocsish\n# we import livedocs elsewhere\nfrom x import livedocs\nimport a  # livedocs, b\n")
    (old_repo / "naïve.py").write_text("import json, livedocs\n")
    _commit(old_repo, "scripts")
    assert cli.main(["init", "--vault", "vault", "--repo", str(old_repo), "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert next(l for l in out if "they mention .livedocs" in l).endswith(": .gitattributes, check.py")
    assert next(l for l in out if "they import livedocs" in l).endswith(": check.py, dist.py, naïve.py")


@needs_drift
def test_the_cache_follows_a_move_that_arrived_by_a_merge(old_repo, monkeypatch, capsys):
    """Git moves what it tracks. The gate's log stayed in the old folder, whose ignore rule had moved, so the next
    `git add -A` staged it."""
    monkeypatch.chdir(old_repo)
    _commit(old_repo, "old")
    log = lambda folder: old_repo / "vault" / folder / "cache" / "precommit.jsonl"  # noqa: E731
    log(".livedocs").parent.mkdir()
    log(".livedocs").write_text("1\n")
    _git(old_repo, "checkout", "-qb", "move")
    assert cli.main(["init", "--vault", "vault"]) == 0
    _commit(old_repo, "move")
    log(".livedocs").parent.mkdir(parents=True, exist_ok=True)  # as in a clone that pulls the move
    log(".livedocs").write_text("2\n")
    log(".asbuilt").write_text("3\n")
    _git(old_repo, "add", "-A")
    assert "vault/.livedocs/cache/precommit.jsonl" in _git(old_repo, "diff", "--cached", "--name-only")
    capsys.readouterr()
    assert pre_commit.main() == 1  # a commit of nothing else would be an empty one
    out = capsys.readouterr().out
    assert "left asbuilt's cache out of this commit (vault/.livedocs/cache/precommit.jsonl)" in out and "nothing else is staged" in out
    assert _git(old_repo, "status", "--porcelain") == ""
    assert log(".asbuilt").read_text().startswith("3\n") and not (old_repo / "vault/.livedocs").exists()
    assert (old_repo / "vault/.asbuilt/cache/.gitignore").read_text() == "*\n"  # also for a branch that has no rule for it
    assert (old_repo / "vault/.asbuilt/cache/precommit.before-1.jsonl").read_text() == "2\n"  # another process may write to the live one


@needs_drift
def test_the_cache_is_not_committed_on_a_branch_from_before_the_move(old_repo, monkeypatch, capsys):
    """There the rule that ignores it is for the old folder's name."""
    monkeypatch.chdir(old_repo)
    _commit(old_repo, "old")
    _git(old_repo, "checkout", "-qb", "move")
    assert cli.main(["init", "--vault", "vault"]) == 0
    _commit(old_repo, "move")
    names.cache(old_repo / "vault")
    _git(old_repo, "checkout", "-q", "-")
    assert (old_repo / "vault/.asbuilt/cache").is_dir() and _git(old_repo, "status", "--porcelain") == ""
    (old_repo / "vault/.asbuilt/cache/.gitignore").unlink()  # as 0.5.0 left it
    (old_repo / "vault/.asbuilt/cache/precommit.jsonl").write_text("1\n")
    (old_repo / "other.txt").write_text("x")
    _git(old_repo, "add", "-A")
    assert pre_commit.main() == 0 and "left asbuilt's cache out" in capsys.readouterr().out
    assert _git(old_repo, "diff", "--cached", "--name-only").split() == ["other.txt"]


@needs_drift
def test_a_dry_run_leaves_the_cache_where_it_is(old_repo, monkeypatch):
    monkeypatch.chdir(old_repo)
    assert cli.main(["init", "--vault", "vault"]) == 0
    old = old_repo / "vault/.livedocs/cache/precommit.jsonl"
    old.parent.mkdir(parents=True)
    old.write_text("1\n")
    assert cli.main(["init", "--dry-run"]) == 0 and old.exists()
    assert cli.main(["init"]) == 0 and not old.exists()


def test_the_cache_stays_with_a_checkout_from_before_the_move(tmp_path):
    from asbuilt import names
    for f in (".livedocs/stamps.jsonl", ".livedocs/cache/precommit.jsonl", ".asbuilt/cache/precommit.jsonl"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(f)
    names.take_cache(tmp_path)
    (tmp_path / ".asbuilt/.gitignore").write_text("cache/\n")
    names.take_cache(tmp_path)
    assert (tmp_path / ".livedocs/cache/precommit.jsonl").read_text() == ".livedocs/cache/precommit.jsonl"
