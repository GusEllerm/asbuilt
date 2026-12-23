"""P40: the tool was called livedocs until 0.3. A project set up then keeps working as it is, and `init`
moves it without losing anything."""

import json
import shutil
import subprocess
import sys

import pytest

from asbuilt import affected as af, check as ck, cli, config, drift_io, githook, install, names, scaffold, stamp as stp, stamps as st
from asbuilt.hooks import pre_commit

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
