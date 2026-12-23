"""The Claude Code hook commands `asbuilt init` writes, run under `sh` with a PATH that lacks asbuilt
(resumed and GUI-launched sessions often have no ~/.local/bin)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from asbuilt import githook, install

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


def test_bypass_log_silent_when_missing(tmp_path):
    cmd = install.claude_hooks({"bypass-log"})["PostToolUse"][0]["hooks"][0]["command"]
    assert _run(cmd, tmp_path / "home") == ""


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
        monkeypatch.setattr(install, "_launcher", lambda: str(launcher))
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


@pytest.fixture
def project(tmp_path):
    """A repository with a vault that was there first, as `init` finds it."""
    r = _new_repo(tmp_path / "project")
    (r / "vault").mkdir()
    (r / "vault/A.md").write_text("# A\n")
    (r / "AGENTS.md").write_text("# Rules\n")
    return r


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


def test_a_hook_that_runs_the_gate_from_gits_own_folder_is_active(project):
    _hook_file(project / ".git/hooks/pre-commit", f"#!/bin/sh\n{githook.HOOK_LINE}\nmake lint\n")
    log = "\n".join(_init(project).log)
    assert "keep .git/hooks: its pre-commit hook runs asbuilt" in log and "NOT ACTIVE" not in log
