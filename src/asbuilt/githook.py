"""The git pre-commit hook: its text, and switching it on without switching anything else off.

A repository's hooks are shared ground. Other tools add their lines to `.githooks/pre-commit` (Baesian
does), some projects write the whole file, and git reads only one hooks folder. So `init` replaces the
text it wrote and nothing else, leaves an existing hooks folder in charge, and says so when that means
the gate isn't active yet. A hook manager generates the files in that folder and reads the project's own
hooks from another, so that is the file to name.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

from . import __version__
from .writer import Writer

TOOL_DIRS = "$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"  # uv/pipx/drift's installer, Homebrew

_SHEBANG = "#!/bin/sh\n"
_START, _END = "# >>> asbuilt >>>\n", "# <<< asbuilt <<<\n"
_BODY = _START + """# Blocks the commit while a staged code change leaves a vault note unreconciled. Managed by `asbuilt init`:
# edit outside the markers. Skipping it with --no-verify is caught by `asbuilt verify` in CI.
# Each clone switches it on with `git config core.hooksPath .githooks` (`asbuilt init` does this).
# GUI apps (the Obsidian Git plugin, IDEs) run hooks with a minimal PATH, so after PATH this tries the
# launcher this clone recorded at init (git config asbuilt.launcher, never versioned) and the usual
# install directories, which also lets asbuilt find drift.
L=$(command -v asbuilt 2>/dev/null)
[ -n "$L" ] || {{ L=$(git config --get asbuilt.launcher 2>/dev/null); [ -x "$L" ] || L=""; }}
PATH="$PATH:{dirs}"; export PATH
[ -n "$L" ] || L=$(command -v asbuilt 2>/dev/null)
if [ -z "$L" ]; then
  echo "asbuilt: not found (PATH, git config asbuilt.launcher, ~/.local/bin); install it (uv tool install asbuilt) and run asbuilt init, or commit with --no-verify." >&2
  exit 1
fi
"$L" hook pre-commit || exit $?
""".format(dirs=TOOL_DIRS) + _END
PRE_COMMIT = _SHEBANG + _BODY

# The texts `init` wrote when the tool was called livedocs (0.2, then 0.1), to recognise and replace.
_EARLIER = ("""# livedocs: block the commit while a staged code change leaves a vault note unreconciled (D11/D14).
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
""".format(dirs=TOOL_DIRS), """# livedocs: block the commit while a staged code change leaves a vault note unreconciled (D11/D14).
# Versioned in .githooks/; activated per clone with `git config core.hooksPath .githooks`
# (livedocs init does this). Skipping with --no-verify is caught by the same check in CI.
if ! command -v livedocs >/dev/null 2>&1; then
  echo "livedocs: not on PATH; install it (uv tool install livedocs) or commit with --no-verify." >&2
  exit 1
fi
exec livedocs hook pre-commit
""")

HOOK_LINE = "asbuilt hook pre-commit || exit $?"
FIRST = "before any other command"  # a hook often ends in `exec` or `exit`, and nothing after that runs
_CALL = re.compile(r"""(?:(?<![\w.])(?<!\w-)(?:asbuilt|livedocs)|\$\{?(\w+))[}"']* +hook +pre-commit""")


def runs_gate(text: str) -> bool:
    """Whether a hook calls the gate: by name, or through a variable it set to asbuilt's launcher. One that
    only mentions asbuilt, or runs another tool's `hook pre-commit`, doesn't."""
    code = "\n".join(l for l in text.split("\n") if not l.lstrip().startswith("#"))
    return any(m[1] is None or re.search(rf"\b{m[1]}=[^\n]*(asbuilt|livedocs)", code) for m in _CALL.finditer(code))


def hook_text(text: str | None) -> tuple[str | None, str]:
    """(the pre-commit hook to write, or None to leave the file alone; the reason for leaving it)."""
    if text is None or not text.strip():
        return PRE_COMMIT, ""
    text = text.replace("\r\n", "\n")  # sh can't run a hook with CRLF line endings
    if _START in text and _END in text:
        return text[:text.index(_START)] + _BODY + text[text.index(_END) + len(_END):], ""
    for body in _EARLIER:
        if body in text:
            return text.replace(body, _BODY), ""
    if runs_gate(text):
        return None, "it is this project's own hook, and it already runs asbuilt"
    return None, f"asbuilt didn't write it, so the gate is NOT ACTIVE yet. Add this line to it, {FIRST}: {HOOK_LINE}"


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


class Manager(NamedTuple):
    """A program that runs a project's hooks for it."""
    name: str
    mark: str  # what shows that it wrote a clone's hooks
    files: tuple[str, ...]  # what shows that a project uses it; one of them holds the project's own hooks
    add: str  # where in it, and what
    setup: str  # the command that installs it in a clone


_MANAGERS = (
    Manager("husky", r"\.husky\b", (".husky/pre-commit", ".husky"), f"{FIRST} the line `{HOOK_LINE}`", "npx husky"),
    Manager("pre-commit", "generated by pre-commit", (".pre-commit-config.yaml",),
            f"under `repos:` the entry `- {{repo: https://github.com/GusEllerm/asbuilt, rev: v{__version__}, hooks: [{{id: asbuilt-gate}}]}}`",
            "pre-commit install"),
    Manager("lefthook", "lefthook", tuple(f"{d}lefthook.{e}" for d in ("", ".", ".config/") for e in ("yml", "yaml", "toml", "json", "jsonc")),
            "under `pre-commit:` and in it `jobs:` the entry `- run: asbuilt hook pre-commit`", "lefthook install"),
)


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def _leads_here(text: str) -> bool:
    """Whether a hook, or a hook manager's settings, run the gate, or run something that does."""
    return runs_gate(text) or re.search(r"^[^#\n]*(\.githooks/|\b(asbuilt|livedocs)-gate\b)", text, re.M) is not None


_HANDS_OVER = re.compile(r"^[^#\n]*\bgit\b[^#\n]* config\b[^#\n]* (?:--get(?:-all)?|get)\b[^#\n]*\bcore\.hooksPath\b", re.M)


def _activate(repo: Path, w: Writer) -> None:
    """Point git at .githooks/, unless that would switch off hooks this clone already runs."""
    now = config(repo, "core.hooksPath")
    folder = now or subprocess.run(["git", "-C", str(repo), "rev-parse", "--git-path", "hooks"],
                                   capture_output=True, text=True).stdout.strip()
    d = repo / Path(folder).expanduser()  # `folder` may be absolute (a worktree); `/` then keeps it
    if d.resolve() == (repo / ".githooks").resolve():
        return
    active = {f.name: _text(f) for f in sorted(d.iterdir()) if f.is_file() and not f.name.endswith(".sample")
              and os.access(f, os.X_OK)} if d.is_dir() else {}
    hook = active.get("pre-commit", "")
    wrote = next((m for m in _MANAGERS if re.search(m.mark, "\n".join((now, *active.values())))), None)
    manager = wrote or next((m for m in _MANAGERS if any((repo / f).exists() for f in m.files)), None)
    file = manager and next((f for f in manager.files if (repo / f).is_file()), manager.files[0])
    if ".husky" in now:  # a package in a subfolder has its own
        file = now[:now.index(".husky")] + ".husky/pre-commit"
    if wrote:  # what follows the line where its hook hands over never runs
        hook = re.split(r"^\s*(?:exec|\.) ", hook, maxsplit=1, flags=re.M)[0]
    keep = f"keep git config core.hooksPath = {now}" if now else f"keep {folder}"
    listed = file is not None and _leads_here(_text(repo / file))
    ours = _text(repo / ".githooks/pre-commit")
    if _HANDS_OVER.search(hook) and (not ours or _leads_here(ours)):  # it runs the project's own after it, from the folder this setting named before
        every = subprocess.run(["git", "-C", str(repo), "config", "--get-all", "core.hooksPath"], capture_output=True, text=True).stdout.split("\n")
        if any(p and (repo / Path(p).expanduser()).resolve() == (repo / ".githooks").resolve() for p in every):
            w.say(f"{keep}: its pre-commit hook runs the one in .githooks/, and that runs asbuilt")
            return
    if _leads_here(hook) or listed and wrote and "pre-commit" in active:
        w.say(f"{keep}: its pre-commit hook runs asbuilt")
    elif listed:
        w.say(f"{keep}: {file} runs asbuilt, and the gate is NOT ACTIVE in this clone until you run `{manager.setup}`")
    elif not now and not active:
        w.git_config("core.hooksPath", ".githooks")
        if manager:
            w.say(f"CHECK {file}: git runs the hooks of one folder, now .githooks/, so {manager.name}'s don't run in this clone. To "
                  f"have both, add to {file} {manager.add}, then run `git config --unset core.hooksPath` and `{manager.setup}`")
    else:
        why = f"this clone runs hooks from it ({', '.join(active)})" if active else "something else set it"
        how = (f"Add to {file} {manager.add}" + ("" if wrote and "pre-commit" in active else f", then run `{manager.setup}`") if manager else
               f"Add this line to {folder}/pre-commit, {FIRST}: {HOOK_LINE}"
               + ("" if now else " (or move those hooks into .githooks/ and run: git config core.hooksPath .githooks)"))
        w.say(f"{keep}: {why}, and git reads only one hooks folder, so the gate is NOT ACTIVE yet. {how}")


def _record_tools(repo: Path, launcher: str | None, w: Writer) -> None:
    """This machine's tools, for hooks run with a minimal PATH (per clone, in .git/config, never versioned)."""
    for key, path in (("asbuilt.launcher", launcher), ("asbuilt.drift", shutil.which("drift"))):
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
