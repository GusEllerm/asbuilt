"""The Claude Code hook commands `asbuilt init` writes, run under `sh` with a PATH that lacks asbuilt
(resumed and GUI-launched sessions often have no ~/.local/bin)."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from asbuilt import cli, config, drift_io, githook, hooks, install

BARE_PATH = "/usr/bin:/bin"


def _fake(d: Path, body: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / "asbuilt"
    p.write_text(f"#!/bin/sh\n{body}\n")
    p.chmod(0o755)
    return p


def _run(cmd: str, home: Path) -> str:
    r = subprocess.run(["sh", "-c", cmd], input="{}", capture_output=True, text=True,
                       env={"PATH": BARE_PATH, "HOME": str(home)})
    assert r.returncode == 0, r.stderr
    return r.stdout


def _stop(pinned: str | None = None) -> str:
    return install.claude_hooks(set(install.HOOKS), pinned=pinned)["Stop"][0]["hooks"][0]["command"]


def test_pinned_launcher_found_off_path(tmp_path):
    exe = _fake(tmp_path / "some bin", "echo ran \"$@\"")
    assert _run(_stop(str(exe)), tmp_path / "home") == "ran hook stop\n"


def test_home_local_bin_found_off_path(tmp_path):
    home = tmp_path / "home"
    _fake(home / ".local" / "bin", "echo ran \"$@\"")
    assert _run(_stop(), home) == "ran hook stop\n"


def test_stop_not_found_is_a_user_message_not_context(tmp_path):
    out = json.loads(_run(_stop(str(tmp_path / "gone" / "asbuilt")), tmp_path / "home"))
    # additionalContext on Stop starts a new turn; a missing launcher then loops every reply
    assert set(out) == {"systemMessage"}
    assert "not found" in out["systemMessage"]


def test_stop_crash_is_a_user_message(tmp_path):
    exe = _fake(tmp_path / "bin", "exit 1")
    out = json.loads(_run(_stop(str(exe)), tmp_path / "home"))
    assert set(out) == {"systemMessage"} and "crashed" in out["systemMessage"]


def test_read_gate_fallback_stays_context(tmp_path):
    hooks = install.claude_hooks(set(install.HOOKS))
    cmd = hooks["PostToolUse"][0]["hooks"][0]["command"]
    out = json.loads(_run(cmd, tmp_path / "home"))
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert "not found" in ctx and "UNVERIFIED" in ctx


@pytest.mark.parametrize("command", [
    'L=$(command -v asbuilt || command -v "$HOME/.local/bin/asbuilt"); [ -z "$L" ] || "$L" hook bypass-log || true',  # 0.3 to 0.5
    'livedocs hook bypass-log || true',
])
@pytest.mark.parametrize("name", ["settings.json", "settings.local.json"])
def test_init_takes_out_the_hook_that_0_6_dropped(tmp_path, command, name):
    """It logged when a vault was searched past the tool, for an experiment that is over."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    settings = tmp_path / ".claude" / name
    settings.parent.mkdir()
    theirs = {"type": "command", "command": "./lint.sh"}
    settings.write_text(json.dumps({"model": "opus", "hooks": {"PostToolUse": [
        {"matcher": "Grep|Bash", "hooks": [{"type": "command", "command": command, "timeout": 10}]},
        {"matcher": "Edit", "hooks": [theirs]}]}}))
    install.install_claude(tmp_path)
    cfg = json.loads(settings.read_text())
    assert cfg["model"] == "opus" and cfg["hooks"]["PostToolUse"] == [{"matcher": "Edit", "hooks": [theirs]}]
    assert install._ours(json.loads((tmp_path / ".claude/settings.local.json").read_text())) == {"stop"}
    before = {p: p.read_text() for p in settings.parent.iterdir()}
    install.install_claude(tmp_path)
    assert {p: p.read_text() for p in settings.parent.iterdir()} == before


def test_shared_settings_carry_no_machine_path(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    local = json.loads(install.install_claude(tmp_path).read_text())
    shared = json.loads(install.install_claude(tmp_path, shared=True).read_text())
    launcher = install._launcher()
    if launcher:
        assert launcher in json.dumps(local)
        assert launcher not in json.dumps(shared)
    assert "$HOME/.local/bin/asbuilt" in json.dumps(shared)


def _hook_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".githooks").mkdir()
    (repo / ".githooks" / "pre-commit").write_text(install.PRE_COMMIT)
    return repo


def _hook(repo: Path, home: Path) -> subprocess.CompletedProcess:
    # GUI apps (the Obsidian Git plugin) run hooks with this PATH and nothing else
    return subprocess.run(["sh", ".githooks/pre-commit"], cwd=repo, capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(home), "GIT_CONFIG_GLOBAL": "/dev/null"})


def test_pre_commit_finds_the_launcher_recorded_in_git_config(tmp_path):
    repo = _hook_repo(tmp_path)
    exe = _fake(tmp_path / "Tools bin", 'echo ran "$@"; echo "PATH=$PATH"')
    subprocess.run(["git", "-C", str(repo), "config", "asbuilt.launcher", str(exe)], check=True)
    r = _hook(repo, tmp_path / "home")
    assert r.returncode == 0 and r.stdout.startswith("ran hook pre-commit")
    assert "/opt/homebrew/bin" in r.stdout and "/.local/bin" in r.stdout  # so asbuilt can find drift too


def test_pre_commit_falls_back_to_home_local_bin(tmp_path):
    repo, home = _hook_repo(tmp_path), tmp_path / "home"
    _fake(home / ".local" / "bin", 'echo ran "$@"')
    assert _hook(repo, home).stdout == "ran hook pre-commit\n"


def test_pre_commit_says_what_is_missing(tmp_path):
    r = _hook(_hook_repo(tmp_path), tmp_path / "home")
    assert r.returncode == 1 and "asbuilt.launcher" in r.stderr and "--no-verify" in r.stderr


def test_init_records_this_machines_tools(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    install.install_git(tmp_path)
    cfg = subprocess.run(["git", "-C", str(tmp_path), "config", "--list", "--local"], capture_output=True, text=True).stdout
    assert "core.hookspath=.githooks" in cfg
    if install._launcher():
        assert "asbuilt.launcher=" in cfg


# --- never overwrite what init didn't write (P39) ---

def _init(repo: Path, **kw) -> install.Writer:
    w = install.Writer(repo, **kw)
    install.install_config(repo, "vault", w=w)
    install.install_git(repo, w)
    install.install_claude(repo, w=w)
    return w


def _new_repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def _conf(repo: Path, key: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "config", "--local", "--get", key], capture_output=True, text=True).stdout.strip()


def test_init_updates_its_own_text_inside_a_shared_hook(tmp_path):
    repo = _new_repo(tmp_path)
    hook = repo / ".githooks/pre-commit"
    hook.parent.mkdir()
    before, after = "#!/bin/sh\n# >>> other >>>\nother-tool check || exit $?\n# <<< other <<<\n", "# the end\n"
    hook.write_text(before + githook._EARLIER[0] + after)
    _init(repo)
    assert hook.read_text() == before + install.PRE_COMMIT.removeprefix("#!/bin/sh\n") + after


def test_init_keeps_a_hook_it_did_not_write(tmp_path):
    repo = _new_repo(tmp_path)
    hook = repo / ".githooks/pre-commit"
    hook.parent.mkdir()
    for text, active in (("#!/bin/sh\nmake lint\n", False), ('#!/bin/sh\nexec .venv/bin/asbuilt hook pre-commit\n', True)):
        hook.write_text(text)
        log = "\n".join(_init(repo).log)
        assert hook.read_text() == text
        assert ("NOT ACTIVE" in log) is not active and "keep .githooks/pre-commit" in log


def test_init_leaves_an_active_hooks_folder_in_charge(tmp_path):
    repo = _new_repo(tmp_path)
    lfs = repo / ".git/hooks/pre-push"
    lfs.parent.mkdir(exist_ok=True)
    lfs.write_text("#!/bin/sh\ngit lfs pre-push\n"); lfs.chmod(0o755)
    log = "\n".join(_init(repo).log)
    assert _conf(repo, "core.hooksPath") == "" and "pre-push" in log and "NOT ACTIVE" in log
    subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath", ".husky"], check=True)
    log = "\n".join(_init(repo).log)
    assert _conf(repo, "core.hooksPath") == ".husky" and "NOT ACTIVE" in log


def test_init_keeps_other_claude_hooks_even_in_the_same_group(tmp_path):
    repo = _new_repo(tmp_path)
    p = install.install_claude(repo)
    cfg = json.loads(p.read_text())
    cfg["hooks"]["Stop"][0]["hooks"].append({"type": "command", "command": "say done"})
    p.write_text(json.dumps(cfg))
    install.install_claude(repo)
    cmds = [h["command"] for g in json.loads(p.read_text())["hooks"]["Stop"] for h in g["hooks"]]
    assert len(cmds) == 2 and "say done" in cmds and sum("hook stop" in c for c in cmds) == 1
    own = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": ".venv/bin/asbuilt hook stop"}]}]}}
    p.write_text(json.dumps(own))
    install.install_claude(repo)
    assert json.loads(p.read_text()) == own


def test_a_working_launcher_is_not_repointed_by_another_worktree(tmp_path, monkeypatch):
    repo = _new_repo(tmp_path / "repo")
    tool = _fake(tmp_path / "tools", "true")
    venv = _fake(tmp_path / "wt" / ".venv" / "bin", "true")
    for launcher, expect in ((venv, venv), (tool, tool), (venv, tool)):  # a virtualenv's yields to a real install
        monkeypatch.setattr(install, "_launcher", lambda launcher=launcher: str(launcher))
        install.install_git(repo)
        assert _conf(repo, "asbuilt.launcher") == str(expect)
    tool.unlink()
    install.install_git(repo)  # a dead one is replaced
    assert _conf(repo, "asbuilt.launcher") == str(venv)


def test_a_dry_run_lists_what_a_real_run_does_and_changes_nothing(tmp_path):
    from asbuilt import scaffold
    repo = _new_repo(tmp_path)
    tree = lambda: {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*") if p.is_file()}
    before = tree()
    said = scaffold.new_vault(repo, "docs/vault", dry=True)
    assert tree() == before
    assert scaffold.new_vault(repo, "docs/vault") == said
    made = {l.removeprefix("create ") for l in said if l.startswith("create ")}
    assert made == {f for f in set(tree()) - set(before) if not f.startswith(".git/")}
    assert scaffold.new_vault(repo, "docs/vault") == []  # and a second run has nothing to do


def test_a_new_vault_has_no_dangling_names(tmp_path):
    from asbuilt import coverage as cov, scaffold
    repo = _new_repo(tmp_path)
    scaffold.new_vault(repo, "docs/vault")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    assert [r.note for r in cov.coverage(repo, "docs/vault") if r.dangling] == []


def test_this_machines_settings_stay_out_of_git(tmp_path, monkeypatch):
    """They hold the path of the user's home. Claude Code has git ignore the file when it makes it; `init` made
    it in a repository where nothing did, one `git add -A` away from being published."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "none"))  # where git looks for a global ignore file
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path / "r"), *a], check=True, capture_output=True, text=True).stdout
    (tmp_path / "r").mkdir()
    git("init", "-q")
    (tmp_path / "r/.gitignore").write_text("dist/")
    for _ in range(2):
        install.install_claude(tmp_path / "r")
    assert (tmp_path / "r/.gitignore").read_text() == "dist/\n.claude/settings.local.json\n"
    git("add", "-A")
    assert "settings.local.json" not in git("ls-files")
    git("add", "-f", ".claude/settings.local.json")  # a project that shares it on purpose
    (tmp_path / "r/.gitignore").write_text("dist/\n")
    install.install_claude(tmp_path / "r")
    assert (tmp_path / "r/.gitignore").read_text() == "dist/\n"


# --- a setup that stops changes nothing, and what it can't do it says (the review of 0.5) ---

NEEDS_USER = pytest.mark.skipif(os.geteuid() == 0, reason="root can write to a read-only file")


@pytest.fixture
def project(tmp_path):
    """A repository with a vault that was there first, as `init` finds it."""
    r = _new_repo(tmp_path / "project")
    (r / "vault").mkdir()
    (r / "vault/A.md").write_text("# A\n")
    (r / "AGENTS.md").write_text("# Rules\n")
    return r


def _tree(repo: Path) -> dict[str, bytes]:
    return {p.relative_to(repo).as_posix(): p.read_bytes() for p in repo.rglob("*") if p.is_file()}


def _cli(repo: Path, *a: str, vault: str = "vault") -> int:
    return cli.main(["init", "--vault", vault, "--repo", str(repo), *a])


def test_init_wants_a_vault_that_is_there(project, capsys):
    """A mistyped name used to become the vault: from then on the gate and `verify` passed everything."""
    assert _cli(project) == 0
    before = _tree(project)
    for dry in ((), ("--dry-run",)):
        assert _cli(project, *dry, vault="valut") == 2
        assert "no folder valut" in (err := capsys.readouterr().err) and "asbuilt new-vault valut" in err
    assert _tree(project) == before and config.load(project).vault == "vault"


def test_init_says_that_it_changes_the_vault(project, capsys):
    _cli(project)
    (project / "notes").mkdir()
    capsys.readouterr()
    assert _cli(project, vault="notes") == 0
    assert "change the vault from vault to notes: nothing checks the notes in vault any more" in capsys.readouterr().out
    _cli(project, vault="notes")
    assert "change the vault" not in capsys.readouterr().out


@pytest.mark.parametrize("obstacle, says", [
    pytest.param(lambda r: (r / "AGENTS.md").chmod(0o444), "can't write AGENTS.md: it is read-only", marks=NEEDS_USER),
    (lambda r: (r / ".githooks").write_text("x"), "can't write .githooks/pre-commit: .githooks is not a folder"),
    (lambda r: ((r / ".asbuilt").mkdir(), (r / ".asbuilt/config.json").write_text('{"vault": "vault",}')), "config.json is not valid JSON"),
    (lambda r: ((r / ".asbuilt").mkdir(), (r / ".asbuilt/config.json").write_text("[]")), "config.json has to be a JSON object"),
    (lambda r: shutil.rmtree(r / ".git"), "has to be a git repository"),
])
def test_what_stops_init_stops_it_before_the_first_write(project, obstacle, says, capsys):
    obstacle(project)
    before = _tree(project)
    for dry in (("--dry-run",), ()):
        assert _cli(project, *dry) == 2
        assert says in capsys.readouterr().err
    assert _tree(project) == before


def test_a_failure_nobody_could_foresee_says_what_was_done(project, capsys):
    (project / ".git/config.lock").write_text("")  # another git at work
    assert _cli(project) == 2
    err = capsys.readouterr().err
    assert "Done before that:" in err and "create .asbuilt/config.json" in err and "set git config" not in err
    (project / ".git/config.lock").unlink()
    assert _cli(project) == 0 and _conf(project, "core.hooksPath") == ".githooks"


@pytest.mark.parametrize("text", ['{\n  // mine\n  "env": {}\n}\n', "[]\n", '{"hooks": {"Stop": "say done"}}\n'])
def test_settings_init_cannot_read_are_left_and_the_rest_is_set_up(project, text, capsys):
    p = project / ".claude/settings.json"
    p.parent.mkdir()
    p.write_text(text)
    for dry in (("--dry-run",), ()):
        assert _cli(project, *dry) == 0
        assert "CHECK .claude/settings.json" in (out := capsys.readouterr().out) and "Claude Code hooks were left as they are" in out
    assert p.read_text() == text and not (project / ".claude/settings.local.json").exists()
    assert _conf(project, "core.hooksPath") == ".githooks" and "asbuilt brief" in (project / "AGENTS.md").read_text()


def test_init_changes_only_its_own_lines_of_a_settings_file(project):
    p = project / ".claude/settings.json"
    p.parent.mkdir()
    p.write_text('{\n\t"env": {\n\t\t"NAME": "café"\n\t},\n\t"hooks": null\n}\n')
    _cli(project, "--shared")
    text = p.read_text()
    assert text.startswith('{\n\t"env": {\n\t\t"NAME": "café"\n\t},\n\t"hooks": {\n\t\t"Stop"') and "hook stop" in text


def test_a_byte_that_is_not_utf_8_stays(project):
    (project / "AGENTS.md").write_bytes(b"# R\xe8gles\n")
    hook = project / ".githooks/pre-commit"
    hook.parent.mkdir()
    hook.write_bytes(b"#!/bin/sh\n# v\xe9rifier\n" + githook._EARLIER[0].encode())
    assert _cli(project) == 0
    assert (project / "AGENTS.md").read_bytes().startswith(b"# R\xe8gles\n\n## Live documentation (asbuilt)")
    assert hook.read_bytes().startswith(b"#!/bin/sh\n# v\xe9rifier\n") and b"asbuilt" in hook.read_bytes()


# --- hook managers: git runs what they generate, and the project's own hooks are in another file ---

HUSKY = '#!/usr/bin/env sh\n. "$(dirname "$0")/h"\n'
PRE_COMMIT_COM = "#!/usr/bin/env bash\n# File generated by pre-commit: https://pre-commit.com\nexec pre-commit hook-impl --hook-type=pre-commit\n"
LEFTHOOK = '#!/bin/sh\ncall_lefthook()\n{\n  lefthook "$@"\n}\n\ncall_lefthook run "pre-commit" "$@"\n'


def _hook_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@pytest.mark.parametrize("hook, folder, text, file, line, setup", [
    (".husky/_/pre-commit", ".husky/_", HUSKY, ".husky/pre-commit", githook.HOOK_LINE + "\n", "npx husky"),
    (".git/hooks/pre-commit", "", PRE_COMMIT_COM, ".pre-commit-config.yaml", "repos:\n  - hooks: [{id: asbuilt-gate}]\n", "pre-commit install"),
    (".git/hooks/pre-commit", "", LEFTHOOK, "lefthook.yml", "pre-commit:\n  jobs:\n    - run: asbuilt hook pre-commit\n", "lefthook install"),
])
def test_the_advice_names_the_file_a_hook_manager_reads(project, hook, folder, text, file, line, setup):
    said = lambda: next(l for l in _init(project).log if "hook" in l and ("NOT ACTIVE" in l or "runs asbuilt" in l or l.startswith("CHECK")))
    _hook_file(project / hook, text)
    if folder:
        subprocess.run(["git", "-C", str(project), "config", "core.hooksPath", folder], check=True)
    assert "NOT ACTIVE" in said() and f"Add to {file} " in said() and _conf(project, "core.hooksPath") == folder
    # after the line where the generated hook hands over, nothing runs (and the manager writes the file again)
    if text is not LEFTHOOK:
        _hook_file(project / hook, text + githook.HOOK_LINE + "\n")
        assert "NOT ACTIVE" in said()
        _hook_file(project / hook, text)
    (project / file).parent.mkdir(exist_ok=True)
    (project / file).write_text(line)
    assert "its pre-commit hook runs asbuilt" in said()
    # a clone where the manager isn't installed yet: its own command is what switches the gate on
    (project / hook).unlink()
    subprocess.run(["git", "-C", str(project), "config", "--unset", "core.hooksPath"])
    assert "NOT ACTIVE in this clone" in said() and f"`{setup}`" in said() and _conf(project, "core.hooksPath") == ""


def test_a_hook_manager_that_is_not_installed_here_is_not_switched_off_without_a_word(project):
    (project / "lefthook.yml").write_text("pre-commit:\n  jobs:\n    - run: make lint\n")
    log = "\n".join(_init(project).log)
    assert _conf(project, "core.hooksPath") == ".githooks" and "CHECK lefthook.yml" in log and "lefthook install" in log


def test_the_line_goes_where_a_hook_still_runs_it(project):
    _hook_file(project / ".githooks/pre-commit", "#!/bin/sh\nexec make lint\n")
    assert any("before any other command" in l and "NOT ACTIVE" in l for l in _init(project).log)


def test_a_clones_own_hook_that_hands_over_to_the_projects_is_active(project):
    """Baesian in personal mode: its hook runs the one in the folder that `core.hooksPath` names apart from its own."""
    _hook_file(project / ".git/theirs/pre-commit", """#!/bin/sh
theirs hook pre-commit || exit $?
repo_hooks="$(git config --type=path --get-all core.hooksPath 2>/dev/null | grep -vxF '.git/theirs' | tail -n 1)"
exec "$repo_hooks"/pre-commit "$@"
""")
    git = ["git", "-C", str(project), "config"]
    subprocess.run([*git, "core.hooksPath", ".git/theirs"], check=True)
    assert "NOT ACTIVE" in "\n".join(_init(project).log)
    subprocess.run([*git, "--unset", "core.hooksPath"], check=True)
    for folder in (".githooks", ".git/theirs"):
        subprocess.run([*git, "--add", "core.hooksPath", folder], check=True)
    log = "\n".join(_init(project).log)
    assert "its pre-commit hook runs the one in .githooks/, and that runs asbuilt" in log and "NOT ACTIVE" not in log


@pytest.mark.parametrize("theirs, ours", [
    ("# we took over core.hooksPath on install\nmake lint\n", ""),
    ('exec "$(git config --get-all core.hooksPath | head -n 1)"/pre-commit\n', "#!/bin/sh\nmake lint\n"),
])
def test_a_hook_that_only_looks_as_if_it_hands_over_is_not_active(project, theirs, ours):
    _hook_file(project / ".git/theirs/pre-commit", "#!/bin/sh\n" + theirs)
    if ours:
        _hook_file(project / ".githooks/pre-commit", ours)
    for folder in (".githooks", ".git/theirs"):
        subprocess.run(["git", "-C", str(project), "config", "--add", "core.hooksPath", folder], check=True)
    log = "\n".join(_init(project).log)
    assert "NOT ACTIVE" in log and "that runs asbuilt" not in log


def test_a_hook_that_runs_the_gate_from_gits_own_folder_is_active(project):
    _hook_file(project / ".git/hooks/pre-commit", f"#!/bin/sh\n{githook.HOOK_LINE}\nmake lint\n")
    log = "\n".join(_init(project).log)
    assert "keep .git/hooks: its pre-commit hook runs asbuilt" in log and "NOT ACTIVE" not in log


# --- finding drift, for each repository


def _drift(folder: Path) -> str:
    folder.mkdir(parents=True)
    exe = folder / "drift"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    return str(exe)


def test_each_repository_has_the_drift_that_its_git_settings_name(tmp_path, monkeypatch):
    """The setting of the first repository that a process asked about was used for every other."""
    monkeypatch.setenv("PATH", BARE_PATH)
    monkeypatch.delenv("ASBUILT_DRIFT", raising=False)
    monkeypatch.setattr(drift_io, "_DIRS", (str(tmp_path / "usual"),))
    repos = []
    for name in ("one", "two", "none"):
        r = tmp_path / name
        subprocess.run(["git", "init", "-q", str(r)], check=True)
        exe = _drift(tmp_path / f"drift-{name}")
        if name != "none":
            subprocess.run(["git", "-C", str(r), "config", "asbuilt.drift", exe], check=True)
        repos.append((r, exe))
    (one, its), (two, others), (none, _) = repos
    monkeypatch.chdir(one)
    assert [drift_io.binary(), drift_io.binary(one), drift_io.binary(two), drift_io.binary(str(one))] == [its, its, others, its]
    with pytest.raises(drift_io.DriftMissing):
        drift_io.binary(none)
    usual = _drift(tmp_path / "usual")  # it may be installed while an editor's process runs on
    assert drift_io.binary(none) == usual and drift_io.binary(two) == others
    on_path = _drift(tmp_path / "bin")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{BARE_PATH}")
    assert drift_io.binary(two) == on_path
    monkeypatch.setenv("ASBUILT_DRIFT", others)
    assert drift_io.binary(one) == others
    monkeypatch.setenv("ASBUILT_DRIFT", str(tmp_path / "gone"))
    assert drift_io.binary(one) == on_path


# --- a hook that takes too long

SLOW = """
import sys, time
from asbuilt import hooks
hooks.DEADLINE_S = 1
print("half a li", end="")
with hooks.deadline("PostToolUse"):
    time.sleep(30)
print("ne")
"""


def test_a_hook_that_takes_too_long_answers_that_it_knows_nothing(tmp_path):
    p = subprocess.run([sys.executable, "-c", SLOW], capture_output=True, text=True, timeout=20, cwd=tmp_path)
    assert p.returncode == 0 and p.stderr == ""
    said = json.loads(p.stdout)["hookSpecificOutput"]  # and nothing of what the hook was about to print
    assert said["hookEventName"] == "PostToolUse" and "timed out after 1s" in said["additionalContext"] and "UNVERIFIED" in said["additionalContext"]


@pytest.fixture
def alarm():
    before = signal.getsignal(signal.SIGALRM)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, before)


@pytest.mark.unit
@pytest.mark.parametrize("raises", [False, True])
def test_a_deadline_leaves_the_alarm_as_it_was(alarm, raises, monkeypatch):
    rang = []
    theirs = lambda *_: rang.append(1)
    signal.signal(signal.SIGALRM, theirs)
    signal.alarm(100)
    try:
        with hooks.deadline("Stop"):
            assert signal.getsignal(signal.SIGALRM) is not theirs and 0 < signal.alarm(hooks.DEADLINE_S) <= hooks.DEADLINE_S
            if raises:
                raise ValueError
    except ValueError:
        assert raises
    assert signal.getsignal(signal.SIGALRM) is theirs and signal.alarm(0) > hooks.DEADLINE_S
    signal.alarm(100)
    now = iter((1000.0, 1010.5))
    monkeypatch.setattr(hooks.time, "monotonic", lambda: next(now, 1010.5))
    with hooks.deadline("Stop"):
        pass
    assert 85 <= signal.alarm(0) <= 90  # it isn't set back by the time that the hook took
    with hooks.deadline("Stop"):
        pass
    assert signal.alarm(0) == 0 and not rang


@pytest.mark.unit
def test_where_there_can_be_no_deadline_the_hook_runs_without(alarm, monkeypatch):
    theirs = signal.getsignal(signal.SIGALRM)
    ran = []

    def hook():
        with hooks.deadline("Stop"):  # signal.signal raises in any thread but the main one
            ran.append(signal.getsignal(signal.SIGALRM) is theirs)
    t = threading.Thread(target=hook)
    t.start()
    t.join()
    with monkeypatch.context() as windows:
        windows.delattr(signal, "SIGALRM")
        with hooks.deadline("Stop"):
            ran.append(True)
    assert ran == [True, True]
