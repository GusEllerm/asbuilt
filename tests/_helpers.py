"""What several test files use that is not a fixture (those are in `conftest.py`)."""

import contextlib
import shutil
import subprocess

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


# What `livedocs init` 0.2 wrote to AGENTS.md
BLOCK_0_2 = """## Live documentation (livedocs)

Notes under `docs/vault/` are bound to the code they mention (names in backticks). A pre-commit gate blocks
any commit that changes code a note mentions until the note is reconciled: edit the note and commit
again (the commit stamps it), or if the note is still correct run
`livedocs stamp <note> --ack --reason "<why>"`, `git add -A`, and commit. New and edited notes are stamped
by the commit that contains them; nothing else to run. `livedocs affected` lists the notes your
uncommitted changes touch; `livedocs coverage` shows which claims are anchored. In notes, name symbols
(`getProjects()`, `Box.area`, `<ProjectCard />`): a path to a large module (over 600 lines) binds only
its default export, and a path to a small one binds the whole file, so every change to it asks again.
"""
