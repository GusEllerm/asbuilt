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

from asbuilt import cli, config, drift_io, githook, hooks, install, scaffold
from _helpers import BLOCK_0_5_0, BLOCK_0_5_1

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
    was = install.PRE_COMMIT.removeprefix("#!/bin/sh\n").replace("GUI apps", "Some apps")  # as an earlier version had it
    hook.write_text(before + was + after)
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


@pytest.mark.parametrize("cache", [".cache/uv/archive-v0/LXMHdkhRFDl26e5fkdAld", "my cache/environments-v2/384351ccd92ab8a2", "x/builds-v0/.tmpAb1"])
def test_a_copy_that_uvx_made_is_no_launcher_to_keep(tmp_path, monkeypatch, cache):
    """`uvx 'asbuilt==0.5.1' init`, on the way up from livedocs, records its own copy, and Obsidian's commits went on using 0.5.1."""
    repo = _new_repo(tmp_path / "repo")
    uvx, newer = _fake(tmp_path / cache / "bin", "true"), _fake(tmp_path / "uv/archive-v0/another/bin", "true")
    tool, venv = _fake(tmp_path / "tools", "true"), _fake(tmp_path / "wt/.venv/bin", "true")

    def after(*launchers):
        subprocess.run(["git", "-C", str(repo), "config", "--unset", "asbuilt.launcher"])
        for launcher in launchers:
            monkeypatch.setattr(install, "_launcher", lambda launcher=launcher: str(launcher))
            install.install_git(repo)
        return Path(_conf(repo, "asbuilt.launcher"))
    assert after(uvx) == uvx  # with nothing better there, it beats none
    assert after(uvx, tool) == tool and after(uvx, venv) == venv and after(uvx, newer) == newer
    assert after(tool, uvx) == tool and after(venv, uvx) == venv


def test_what_uv_installs_for_good_is_kept(tmp_path, monkeypatch):
    """`uv tool install` puts the tool in `…/uv/tools/`, and a link to it on PATH."""
    repo = _new_repo(tmp_path / "repo")
    real, other = _fake(tmp_path / "share/uv/tools/asbuilt/bin", "true"), _fake(tmp_path / "tools", "true")
    shim = tmp_path / "bin/asbuilt"
    shim.parent.mkdir()
    shim.symlink_to(real)
    for launcher in (shim, other):
        monkeypatch.setattr(install, "_launcher", lambda launcher=launcher: str(launcher))
        install.install_git(repo)
        assert _conf(repo, "asbuilt.launcher") == str(shim)


def test_a_dry_run_lists_what_a_real_run_does_and_changes_nothing(tmp_path):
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
    from asbuilt import coverage as cov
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


def _claude(repo, name):
    p = repo / ".claude" / name
    return sorted(install._ours(json.loads(p.read_text()))) if p.exists() else None


def test_init_keeps_the_claude_hooks_a_project_chose(tmp_path):
    repo = _new_repo(tmp_path)
    install.install_claude(repo, shared=True)
    install.install_claude(repo)  # a plain re-run, as after an upgrade
    assert _claude(repo, "settings.json") == ["stop"] and _claude(repo, "settings.local.json") is None
    install.install_claude(repo, read_gate=True)  # for this machine only
    install.install_claude(repo)
    assert _claude(repo, "settings.json") == ["stop"] and _claude(repo, "settings.local.json") == ["read-gate"]
    install.install_claude(repo, shared=True)
    assert _claude(repo, "settings.json") == ["read-gate", "stop"] and _claude(repo, "settings.local.json") == []


def test_init_adds_the_hook_for_a_new_session_only_where_it_is_asked_for(tmp_path):
    repo = _new_repo(tmp_path)
    install.install_claude(repo)
    assert _claude(repo, "settings.local.json") == ["stop"]
    p = install.install_claude(repo, brief_hook=True)
    assert _claude(repo, "settings.local.json") == ["session-start", "stop"]
    [group] = json.loads(p.read_text())["hooks"]["SessionStart"]
    assert group["matcher"] == "startup|clear" and group["hooks"][0]["timeout"] == 30 and " hook session-start" in group["hooks"][0]["command"]
    before = p.read_bytes()
    install.install_claude(repo)  # an upgrade keeps it, and doesn't add it twice
    install.install_claude(repo, brief_hook=True)
    assert p.read_bytes() == before
    install.install_claude(repo, brief_hook=True, shared=True)
    assert _claude(repo, "settings.json") == ["session-start", "stop"] and _claude(repo, "settings.local.json") == []
    install.install_claude(repo)
    assert _claude(repo, "settings.json") == ["session-start", "stop"]
    install.install_claude(repo, brief_hook=False)
    assert _claude(repo, "settings.json") == ["stop"] and "SessionStart" not in json.loads((repo / ".claude/settings.json").read_text())["hooks"]
    install.install_claude(repo, brief_hook=False)
    install.install_claude(repo)
    assert _claude(repo, "settings.json") == ["stop"]


def test_init_takes_only_its_own_hook_for_a_new_session_out(tmp_path):
    repo = _new_repo(tmp_path)
    p = install.install_claude(repo, brief_hook=True)
    cfg = json.loads(p.read_text())
    cfg["hooks"]["SessionStart"][0]["hooks"].append({"type": "command", "command": "say hello"})
    p.write_text(json.dumps(cfg))
    install.install_claude(repo, brief_hook=False)
    assert json.loads(p.read_text())["hooks"]["SessionStart"] == [{"matcher": "startup|clear", "hooks": [{"type": "command", "command": "say hello"}]}]


def _group(command, **more):
    return {**more, "hooks": [{"type": "command", "command": command}]}


@pytest.mark.parametrize("group, ours_too", [
    (_group(".venv/bin/asbuilt hook session-start", matcher="startup|clear"), False), (_group("uv run asbuilt brief"), False),
    (_group("uvx asbuilt brief", matcher="startup"), False), (_group("asbuilt brief", matcher="*"), False), (_group("asbuilt brief", matcher="resume"), True), (_group("asbuilt brief", matcher="clear"), True),
    (_group("echo hello", matcher="startup"), True), (_group("asbuilt verify"), True)])
@pytest.mark.parametrize("theirs", ["settings.json", "settings.local.json"])
def test_a_projects_own_hook_for_a_new_session_is_enough(tmp_path, group, ours_too, theirs):
    repo = _new_repo(tmp_path)
    (repo / ".claude").mkdir()
    (repo / ".claude" / theirs).write_text(json.dumps({"hooks": {"SessionStart": [group]}}))
    w = install.Writer(repo)
    install.install_claude(repo, brief_hook=True, w=w)
    assert ("session-start" in _claude(repo, "settings.local.json")) == ours_too
    assert any(f"keep the SessionStart hook in .claude/{theirs}: it is this project's own" in l for l in w.log) != ours_too
    assert group in json.loads((repo / ".claude" / theirs).read_text())["hooks"]["SessionStart"]


@pytest.mark.parametrize("local", [None, '{"model": "opus"}', '{\n    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}\n}'])
def test_a_project_with_hooks_of_its_own_gets_no_file_for_nothing(tmp_path, monkeypatch, local):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)  # Claude Code may have had git ignore the file everywhere
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "none"))
    repo = _new_repo(tmp_path)
    (repo / ".claude").mkdir()
    ours, own = repo / ".claude/settings.local.json", {"hooks": {"Stop": [_group("uv run asbuilt hook stop")], "SessionStart": [_group("uv run asbuilt brief")]}}
    (repo / ".claude/settings.json").write_text(json.dumps(own))
    if local:
        ours.write_text(local)
    w = install.Writer(repo)
    install.install_claude(repo, brief_hook=True, w=w)
    assert (ours.read_text() if ours.exists() else None) == local and not (repo / ".gitignore").exists()
    assert json.loads((repo / ".claude/settings.json").read_text()) == own
    assert [l for l in w.log if not l.startswith("keep the ")] == [] and len(w.log) == 2
    install.install_claude(repo, read_gate=True)  # and one that the project hasn't is written, and kept out of git
    assert _claude(repo, "settings.local.json") == ["read-gate"] and (repo / ".gitignore").read_text() == ".claude/settings.local.json\n"
    install.install_claude(repo)
    assert _claude(repo, "settings.local.json") == ["read-gate"]


def test_a_hook_of_ours_goes_when_the_project_has_its_own(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "none"))
    repo = _new_repo(tmp_path)
    install.install_claude(repo, shared=True)
    assert not (repo / ".gitignore").exists()  # only the file with this machine's paths is kept out of git
    (repo / ".claude/settings.json").unlink()
    install.install_claude(repo)
    assert _claude(repo, "settings.local.json") == ["stop"]
    (repo / ".gitignore").unlink()
    (repo / ".claude/settings.json").write_text(json.dumps({"hooks": {"Stop": [_group("uv run asbuilt hook stop")]}}))
    install.install_claude(repo)
    assert _claude(repo, "settings.local.json") == [] and not (repo / ".gitignore").exists()


def test_a_hook_of_this_machine_takes_none_away_from_the_others(tmp_path):
    repo = _new_repo(tmp_path)
    install.install_claude(repo, shared=True, brief_hook=True)
    before = (repo / ".claude/settings.json").read_bytes()
    own = {"hooks": {"Stop": [_group(".venv/bin/asbuilt hook stop")], "SessionStart": [_group("asbuilt brief")]}}
    (repo / ".claude/settings.local.json").write_text(json.dumps(own))
    w = install.Writer(repo)
    install.install_claude(repo, w=w)
    assert (repo / ".claude/settings.json").read_bytes() == before
    assert [l.split(":")[0] for l in w.log if l.startswith("CHECK")] == [f"CHECK the {e} hook in .claude/settings.local.json" for e in ("Stop", "SessionStart")]


def test_the_flags_for_the_hook_of_a_new_session(project, capsys):
    assert _cli(project, "--brief-hook") == 0 and "session-start" in _claude(project, "settings.local.json")
    assert _cli(project) == 0 and "session-start" in _claude(project, "settings.local.json")
    with pytest.raises(SystemExit) as e:
        _cli(project, "--brief-hook", "--no-brief-hook")
    assert e.value.code == 2 and "not allowed with" in capsys.readouterr().err
    assert _cli(project, "--no-brief-hook", "--dry-run") == 0 and "session-start" in _claude(project, "settings.local.json")
    assert _cli(project, "--no-brief-hook") == 0 and _claude(project, "settings.local.json") == ["stop"]


def test_the_hook_for_a_new_session_runs_as_it_is_written(project):
    """The command in the settings, by the shell, as Claude Code runs it."""
    assert _cli(project, "--brief-hook") == 0
    [group] = json.loads((project / ".claude/settings.local.json").read_text())["hooks"]["SessionStart"]
    exe = _fake(project / "bin", f"exec '{sys.executable}' -m asbuilt.cli \"$@\"")

    def run(source, path):
        p = subprocess.run(["sh", "-c", group["hooks"][0]["command"]], input=json.dumps({"cwd": str(project), "source": source}), capture_output=True,
                           text=True, cwd=project, env=os.environ | {"PATH": path})
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"] if p.stdout else ""
    path = f"{exe.parent}:{os.environ['PATH']}"
    assert run("startup", path).startswith("# project: brief, ") and run("resume", path) == ""
    exe.write_text("#!/bin/sh\nexit 1\n")
    assert "crashed" in (said := run("startup", path)) and "UNVERIFIED" in said


@pytest.mark.unit
@pytest.mark.parametrize("hook, runs", [
    ('uv run asbuilt hook pre-commit || exit $?\n', True),
    ('A=$(command -v asbuilt)\nexec "$A" hook pre-commit\n', True),
    ('exec "${ASBUILT:-asbuilt}" hook pre-commit\n', True),
    ('A="$HOME/work/asbuilt/.venv/bin/asbuilt"  # ours\n"$A" hook pre-commit\n', True),
    ('"$HOME/.local/bin/asbuilt" hook pre-commit || exit $?\n', True),
    ('# after asbuilt\nB=$(command -v baesian)\n"$B" hook pre-commit\n', False),
    ('echo "asbuilt is next door"\nB=other\n"$B" hook pre-commit\n', False),
    ('# asbuilt hook pre-commit\nmake lint\n', False),
])
def test_a_hook_that_only_mentions_asbuilt_does_not_run_it(hook, runs):
    text, why = githook.hook_text("#!/bin/sh\n" + hook)
    assert text is None and ("already runs asbuilt" in why) == runs and ("NOT ACTIVE" in why) != runs


def test_the_managed_hook_lets_later_lines_run(tmp_path):
    repo = _new_repo(tmp_path)
    hook = repo / "hook"
    hook.write_text(githook.PRE_COMMIT + "echo after\n")
    for code, out in ((0, "ran hook pre-commit\nafter\n"), (3, "ran hook pre-commit\n")):
        tool = _fake(repo / "bin", f'echo ran "$@"\nexit {code}')
        r = subprocess.run(["sh", str(hook)], cwd=repo, capture_output=True, text=True, env={"PATH": f"{tool.parent}:{BARE_PATH}", "HOME": "/none"})
        assert (r.returncode, r.stdout) == (code, out)


# --- the instructions in AGENTS.md: `init` replaces what is between its two lines, and nothing else (D9) ---

START, END = "<!-- >>> asbuilt >>> -->\n", "<!-- <<< asbuilt <<< -->\n"
NOW = install.AGENTS_BLOCK.format(vault="docs/vault")
UNMARKED = pytest.mark.parametrize("was", [BLOCK_0_5_0, BLOCK_0_5_1], ids=["0.5.0", "0.5.1"])
CRLF = pytest.mark.parametrize("end", ["\n", "\r\n"], ids=["LF", "CRLF"])


def _agents(folder: Path, text: str, *, vault: str = "docs/vault", extra: str = "", name: str = "AGENTS.md") -> tuple[str, list[str]]:
    """What the file is after `init`, and what that says."""
    (folder / name).write_bytes(text.encode())
    w = install.Writer(folder)
    install.install_agents_block(folder, vault, extra, w)
    return (folder / name).read_bytes().decode(), w.log


@pytest.mark.unit
@CRLF
def test_the_block_comes_with_lines_around_it_and_a_second_run_changes_nothing(tmp_path, end):
    assert NOW.startswith("\n" + START + "## Live documentation (asbuilt)\n") and NOW.endswith("about that line.\n" + END)
    text, _ = _agents(tmp_path, f"# Rules{end}", extra="Our layout.\n")
    assert text == ("# Rules\n" + NOW + "\nOur layout.\n").replace("\n", end)
    for extra in ("Our layout.\n", "", "Another.\n"):
        assert _agents(tmp_path, text, extra=extra) == (text, [])


@pytest.mark.unit
@CRLF
@pytest.mark.parametrize("below", ["", "Straight below.\n", "\nOur layout.\n\n## Mine\n\nMore.\n"])
def test_only_what_is_between_the_lines_is_replaced(tmp_path, end, below):
    """Whatever stands there: an earlier version's words, or an edit. The vault may be another one by now."""
    above = "# Rules\n\nSee `notes/`.\n\n"
    for old in (NOW.strip("\n").replace("docs/vault", "notes"), START + "Some other words.\n\n## Another heading\n" + END.strip()):
        was = f"{above}{old}\n{below}".replace("\n", end)
        assert _agents(tmp_path, was)[0] == (above + NOW.lstrip("\n") + below).replace("\n", end)


RULE = """When your change edits code and notes, check what you wrote before you commit: read `git diff --staged -- '{}'`
and check each new statement against the code as it is now. Correct what is wrong, then commit.

"""


@pytest.mark.unit
def test_the_block_asks_whoever_writes_to_check_it():
    assert install.AGENTS_BLOCK.count("{vault}") == 2 and "{" not in install.AGENTS_BLOCK.replace("{vault}", "")
    text = install.AGENTS_BLOCK.format(vault="Project notes/v")  # quoted, or git would take a folder with a space in it for two paths
    assert f"which claims are checked.\n\n{RULE.format('Project notes/v')}In notes, name the code" in text


@pytest.mark.unit
@CRLF
@pytest.mark.parametrize("words", [BLOCK_0_5_1, NOW.split(START)[1].split(END)[0].replace(RULE.format("docs/vault"), "")], ids=["0.6", "0.7.0"])
def test_a_block_of_an_earlier_version_gets_the_rule(tmp_path, end, words):
    """0.6 put its two lines around the words of 0.5.1."""
    was = "# Rules\n\n" + START + words + END + "\nMine.\n"
    assert "git diff --staged" not in was
    text, log = _agents(tmp_path, was.replace("\n", end))
    assert text == ("# Rules\n" + NOW + "\nMine.\n").replace("\n", end) and log == ["update AGENTS.md"]
    assert _agents(tmp_path, text) == (text, [])


@pytest.mark.unit
def test_lines_at_the_very_end_or_with_spaces_after_them_count(tmp_path):
    for was in (START + "x\n" + END.strip(), START.replace("\n", "  \n") + "x\n" + END.replace("\n", "\t\n")):
        text, log = _agents(tmp_path, "# Rules\n\n" + was)
        assert text.rstrip("\n") == ("# Rules\n" + NOW).rstrip("\n") and log == ["update AGENTS.md"]


@pytest.mark.unit
@pytest.mark.parametrize("block", [NOW.lstrip("\n").replace("Before you start", "First"), BLOCK_0_5_1, BLOCK_0_5_0])
def test_a_file_with_both_kinds_of_line_ends_gets_the_block_too(tmp_path, block):
    text, log = _agents(tmp_path, "# Rules\n\n" + block.replace("\n", "\r\n") + "\r\n    Mine.\r\n")
    assert text.replace("\r\n", "\n") == "# Rules\n" + NOW + "\n    Mine.\n" and log == ["update AGENTS.md"]
    assert _agents(tmp_path, text) == (text, [])


@pytest.mark.unit
@pytest.mark.parametrize("text", [START + "x\n", "x\n" + END, END + "x\n" + START, START + BLOCK_0_5_1, BLOCK_0_5_1 + END], ids=[
    "no end", "no start", "the wrong way round", "0.5.1 and no end", "0.5.1 and no start"])
def test_one_line_without_the_other_is_left_alone_and_said(tmp_path, text):
    """What belongs to the block can't be told. Adding one more, or replacing up to the end of the file, would be worse."""
    after, log = _agents(tmp_path, "# Rules\n\n" + text + "\nMine.\n")
    assert after == "# Rules\n\n" + text + "\nMine.\n"
    assert len(log) == 1 and log[0].startswith("CHECK AGENTS.md") and START.strip() in log[0] and END.strip() in log[0]


@pytest.mark.unit
def test_a_line_of_ours_that_a_project_quotes_above_does_not_take_what_is_between(tmp_path):
    above = f"# Rules\n\nDon't touch what is below\n{START}\nOurs to write.\n"
    assert _agents(tmp_path, above + NOW.replace("Before you start", "First")) == (above + NOW, ["update AGENTS.md"])


@pytest.mark.unit
@UNMARKED
@CRLF
@pytest.mark.parametrize("below", ["", "\n    indented code\n\nMore.\n", "\n## Next\n", "\nStart at `docs/vault/Home.md`.\n\n# Other\n",
                                   "\n<!-- baesian:begin -->\n## Decisions (Baesian)\n\nText.\n<!-- baesian:end -->\n"])
def test_a_block_without_lines_gets_them_and_what_follows_stays_to_the_letter(tmp_path, was, end, below):
    """Another tool may compare its own block, straight below ours, with what it wrote."""
    text, log = _agents(tmp_path, ("# Rules\n\n" + was + below).replace("\n", end))
    assert text == ("# Rules\n" + NOW + below).replace("\n", end) and log == ["update AGENTS.md"]
    assert _agents(tmp_path, text) == (text, [])


@pytest.mark.unit
@UNMARKED
def test_the_instructions_name_the_vault_that_is_checked(tmp_path, was):
    text, _ = _agents(tmp_path, "# Rules\n\nOld notes: `docs/vault/`.\n\n" + was, vault="notes")
    head, now = text.split(START)
    assert "`docs/vault/`" in head and "Notes under `notes/` are bound" in now and "docs/vault" not in now


@pytest.mark.unit
@UNMARKED
@pytest.mark.parametrize("vault", ["path", "path/to"])
def test_a_vault_that_is_called_as_the_path_in_the_example_is(tmp_path, was, vault):
    """The block has `path/to/file.py#name` in it, which isn't about the vault."""
    for now in (vault, "docs/vault"):
        text, log = _agents(tmp_path, "# Rules\n\n" + was.replace("docs/vault", vault) + "\nMine.\n", vault=now)
        assert text == "# Rules\n" + NOW.replace("docs/vault", now) + "\nMine.\n" and log == ["update AGENTS.md"]


@pytest.mark.unit
@UNMARKED
def test_an_upgrade_reaches_the_instructions_in_both_files(tmp_path, was):
    _agents(tmp_path, "# Claude\n\n" + was, name="CLAUDE.md")
    (tmp_path / "CLAUDE.md").write_text("# Claude\n\n" + was)
    assert _agents(tmp_path, "# Agents\n\n" + was) == ("# Agents\n" + NOW, ["update AGENTS.md", "update CLAUDE.md"])
    assert (tmp_path / "CLAUDE.md").read_text() == "# Claude\n" + NOW
    (tmp_path / "CLAUDE.md").write_text("# Mine\n")  # one file is enough for new instructions
    _agents(tmp_path, "# Agents\n")
    assert (tmp_path / "CLAUDE.md").read_text() == "# Mine\n"


@pytest.mark.unit
@CRLF
@pytest.mark.parametrize("text, says", [
    (BLOCK_0_5_1.replace("nothing else to run", "that is all"), None),
    (BLOCK_0_5_0.replace("nothing else to run", "that is all"), "A path to a Python file binds nothing by itself"),
    ("## Live documentation (asbuilt)\n\nNotes under `docs/vault/` are bound to code.\n", "asbuilt brief"),
    ("`livedocs stamp` the notes you change.\n", "`livedocs` is `asbuilt` now"),
    ("## Live documentation (livedocs)\n\nRun `livedocs affected`.\n", "`livedocs` is `asbuilt` now"),  # 0.2's, which 0.5.1 brings up to date
    ("Run `asbuilt brief` first.\n", None),
])
def test_words_that_somebody_edited_stay(tmp_path, end, text, says):
    was = f"# Rules\n\n{text}\nMine.\n".replace("\n", end)
    after, log = _agents(tmp_path, was)
    assert after == was and len(log) == (says is not None) and all(says in l and "AGENTS.md" in l for l in log)


def test_what_a_new_vault_says_about_its_layout_outlives_the_next_init(project):
    scaffold.new_vault(project, "notes")
    text = (project / "AGENTS.md").read_text()
    ours, layout = text.split(END)
    assert "`notes/Home.md`" in layout and "`notes/Home.md`" not in ours
    assert _cli(project, vault="notes") == 0 and (project / "AGENTS.md").read_text() == text
    (project / "AGENTS.md").write_text(text.replace("Before you start", "First") + "\nOurs.\n")
    assert _cli(project, vault="notes") == 0 and (project / "AGENTS.md").read_text() == text + "\nOurs.\n"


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
    ours = githook.PRE_COMMIT.removeprefix("#!/bin/sh\n")
    hook.write_bytes(b"#!/bin/sh\n# v\xe9rifier\n" + ours.replace("GUI apps", "Some apps").encode())  # as another version wrote it
    assert _cli(project) == 0
    assert (project / "AGENTS.md").read_bytes().startswith(b"# R\xe8gles\n\n<!-- >>> asbuilt >>> -->\n## Live documentation (asbuilt)\n")
    assert hook.read_bytes() == b"#!/bin/sh\n# v\xe9rifier\n" + ours.encode()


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
    its_own = SLOW.replace("hooks.DEADLINE_S = 1\n", "").replace('"PostToolUse"', '"SessionStart", seconds=2')
    p = subprocess.run([sys.executable, "-c", its_own], capture_output=True, text=True, timeout=20, cwd=tmp_path)
    assert p.returncode == 0 and "timed out after 2s" in json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]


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
    with hooks.deadline("Stop", seconds=60):  # one that has more to do says so
        assert 50 < signal.alarm(0) <= 60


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
