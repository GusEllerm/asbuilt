"""What several test files use that is not a fixture (those are in `conftest.py`)."""

import contextlib
import shutil
import subprocess
import sys

import pytest

from asbuilt import checker as ck, cli, stamp as stp, stamps as st
from asbuilt.hooks import pre_commit

V = "docs/vault"
STAMPS = f"{V}/.asbuilt/stamps.jsonl"

needs_drift = pytest.mark.skipif(shutil.which("drift") is None, reason="drift is not installed")


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)


def _commit(r, *paths, blocked=False):
    """Commit through the gate, which is called here and not installed as a hook."""
    _git(r, "add", *(paths or ("-A",)))
    assert pre_commit.main() == int(blocked)
    if not blocked:
        _git(r, "commit", "-qm", "x")


def _hook(r):
    """The gate as a hook of git's, for what `git commit` does before and after it."""
    hook = r / ".git/hooks/pre-commit"
    hook.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m asbuilt.cli hook pre-commit\n')
    hook.chmod(0o755)


def _real(r, *a):
    """`git commit`, with whatever hook there is."""
    p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", *a], cwd=r, capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def _sub(r, path, a, b):
    p = r / path
    assert a in p.read_text()
    p.write_text(p.read_text().replace(a, b))


def _ack(r, note):
    stp.stamp(r, "docs/vault", note, by="t", verdict=st.ACK, reason="still right")


def _verify(*a):
    return cli.main(["verify", *a])


def _state(r, note="A.md"):
    return ck.check(r, "docs/vault", note)


def _note(r, text, name="N.md"):
    (r / V / name).write_text(f"# N\n\n{text}\n")


def _targets(r, note="N.md"):
    return set(st.load(r / V).latest(note).bindings)


@contextlib.contextmanager
def template(folder, *, cwd=False):
    """A repository that is made once, for `clone` to copy. `cwd`: work in it meanwhile, as the gate expects."""
    r = folder.resolve()
    r.mkdir(parents=True, exist_ok=True)
    with pytest.MonkeyPatch.context() as mp:
        if cwd:
            mp.chdir(r)
        yield r


def clone(made, to):
    """A copy of a template, for one test to change. git tells an unchanged file by its inode too, so the index is refreshed."""
    shutil.copytree(made, to, symlinks=True, dirs_exist_ok=True)
    _git(to, "update-index", "-q", "--refresh")
    return to


# What `init` wrote to AGENTS.md before it put its lines around it, for the vault docs/vault
BLOCK_0_5_1 = """## Live documentation (asbuilt)

Before you start, run `asbuilt brief`: where the project stands and how old that is, what changed since, which
notes to trust and which to read. `asbuilt brief <words or paths>` finds the notes about a task.

Notes under `docs/vault/` are bound to the code they mention (names in backticks). A pre-commit gate blocks
any commit that changes code a note mentions until the note is reconciled: edit the note and commit
again (the commit stamps it), or if it is still right run `asbuilt ack <note> ... -m "<why>"` and commit.
New and edited notes are stamped by the commit that contains them; nothing else to run. `asbuilt affected`
lists the notes your uncommitted changes touch; `asbuilt coverage` shows which claims are checked.

In notes, name the code a sentence is about: `getProjects()`, `Box.area`, `<ProjectCard />`,
`package.json#scripts.build`. Where several files define a name, write `path/to/file.py#name`. A path to a
Python file binds nothing by itself, and a path to a JSON or TOML file only says that the file exists. A path to
a TypeScript, JavaScript or Astro module of up to 600 lines binds the whole file, so every change to it asks; a
path to a larger one binds only its default export. When you write that something isn't there yet, say until
when: "no export yet, until `run_export()`". The commit that adds it then asks about that line.
"""
BLOCK_0_5_0 = BLOCK_0_5_1.replace(BLOCK_0_5_1[BLOCK_0_5_1.index("A path to a\nPython"):BLOCK_0_5_1.index("When you write that")], """A path to a
module of up to 600 lines binds the whole file, so every change to it asks; a path to a larger one binds only
its default export, and a path to a JSON or TOML file only says that the file exists. """)
