"""The git pre-commit hook: its text, and switching it on without switching anything else off.

A repository's hooks are shared ground. Other tools add their lines to `.githooks/pre-commit` (Baesian
does), some projects write the whole file, and git reads only one hooks folder. So `init` replaces the
text it wrote and nothing else, leaves an existing hooks folder in charge, and says so when that means
the gate isn't active yet.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from .writer import Writer

TOOL_DIRS = "$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"  # uv/pipx/drift's installer, Homebrew

_SHEBANG = "#!/bin/sh\n"
_BODY = """# livedocs: block the commit while a staged code change leaves a vault note unreconciled (D11/D14).
# Versioned in .githooks/; activated per clone with `git config core.hooksPath .githooks`
# (livedocs init does this). Skipping with --no-verify is caught by the same check in CI.
# GUI apps (the Obsidian Git plugin, IDEs) run hooks with a minimal PATH, so after PATH this tries the
# launcher this clone recorded at init (git config livedocs.launcher, never versioned) and the usual
# install directories, which also lets livedocs find drift.
L=$(command -v livedocs 2>/dev/null)
[ -n "$L" ] || {{ L=$(git config --get livedocs.launcher 2>/dev/null); [ -x "$L" ] || L=""; }}
PATH="$PATH:{dirs}"; export PATH
[ -n "$L" ] || L=$(command -v livedocs 2>/dev/null)
if [ -z "$L" ]; then
  echo "livedocs: not found (PATH, git config livedocs.launcher, ~/.local/bin); install it (uv tool install livedocs) and run livedocs init, or commit with --no-verify." >&2
  exit 1
fi
exec "$L" hook pre-commit
""".format(dirs=TOOL_DIRS)
PRE_COMMIT = _SHEBANG + _BODY

# Every earlier text `init` wrote, so an upgrade can recognise and replace it.
_EARLIER = ("""# livedocs: block the commit while a staged code change leaves a vault note unreconciled (D11/D14).
# Versioned in .githooks/; activated per clone with `git config core.hooksPath .githooks`
# (livedocs init does this). Skipping with --no-verify is caught by the same check in CI.
if ! command -v livedocs >/dev/null 2>&1; then
  echo "livedocs: not on PATH; install it (uv tool install livedocs) or commit with --no-verify." >&2
  exit 1
fi
exec livedocs hook pre-commit
""",)

HOOK_LINE = "livedocs hook pre-commit || exit $?"
_RUNS_GATE = re.compile(r"hook pre-commit")


def hook_text(text: str | None) -> tuple[str | None, str]:
    """(the pre-commit hook to write, or None to leave the file alone; the reason for leaving it)."""
    if text is None or not text.strip():
        return PRE_COMMIT, ""
    text = text.replace("\r\n", "\n")  # sh can't run a hook with CRLF line endings
    for body in (_BODY, *_EARLIER):
        if body in text:
            return text.replace(body, _BODY), ""
    if "livedocs" in text and _RUNS_GATE.search(text):
        return None, "it is this project's own hook, and it already runs livedocs"
    return None, f"livedocs didn't write it, so the gate is NOT ACTIVE yet. Add this line to it: {HOOK_LINE}"


def install(repo: Path, launcher: str | None, w: Writer) -> Path:
    hook = repo / ".githooks" / "pre-commit"
    text, why = hook_text(w.read(hook))
    if text is None:
        w.say(f"keep .githooks/pre-commit: {why}")
    else:
        w.write(hook, text, executable=True)
    _activate(repo, w)
    _record_tools(repo, launcher, w)
    return hook


def config(repo: Path, key: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "config", "--get", key], capture_output=True, text=True).stdout.strip()


def _activate(repo: Path, w: Writer) -> None:
    """Point git at .githooks/, unless that would switch off hooks this clone already runs."""
    now = config(repo, "core.hooksPath")
    if now:
        d = Path(now).expanduser()
        d = d if d.is_absolute() else repo / d
        if d.resolve() == (repo / ".githooks").resolve():
            return
        other = d / "pre-commit"
        runs = other.is_file() and re.search(r"livedocs|\.githooks", other.read_text(encoding="utf-8", errors="replace"))
        w.say(f"keep git config core.hooksPath = {now}" + (", whose pre-commit hook leads to livedocs" if runs else
              f". Something else set it, so the gate is NOT ACTIVE yet. Add this line to {now}/pre-commit: {HOOK_LINE}"))
        return
    folder = subprocess.run(["git", "-C", str(repo), "rev-parse", "--git-path", "hooks"],
                            capture_output=True, text=True).stdout.strip()
    d = repo / folder  # `folder` may be absolute (a worktree); `/` then keeps it
    active = sorted(f.name for f in d.iterdir() if f.is_file() and not f.name.endswith(".sample")
                    and os.access(f, os.X_OK)) if folder and d.is_dir() else []
    if active:
        w.say(f"keep {folder}: this clone runs hooks from it ({', '.join(active)}), and git reads only one hooks folder, so "
              f"the gate is NOT ACTIVE yet. Add this line to {folder}/pre-commit: {HOOK_LINE} (or move those hooks into "
              ".githooks/ and run: git config core.hooksPath .githooks)")
        return
    w.git_config("core.hooksPath", ".githooks")


def _record_tools(repo: Path, launcher: str | None, w: Writer) -> None:
    """This machine's tools, for hooks run with a minimal PATH (per clone, in .git/config, never versioned)."""
    for key, path in (("livedocs.launcher", launcher), ("livedocs.drift", shutil.which("drift"))):
        if not path:
            continue
        path, now = str(Path(path).absolute()), config(repo, key)
        # All worktrees of a clone share this setting, so one that works stays: running setup in one
        # worktree used to point the others at that worktree's virtualenv.
        if now and os.access(now, os.X_OK) and not (_in_project_venv(now) and not _in_project_venv(path)):
            continue
        if now != path:
            w.git_config(key, path)


def _in_project_venv(path: str) -> bool:
    """Whether an executable lives in some project's virtualenv, which goes when that checkout goes."""
    return any(d.name in (".venv", "venv") for d in Path(path).parents)
