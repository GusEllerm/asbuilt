"""Claude Code hook entry points and the git pre-commit gate.

Every hook fails closed: any exception or timeout inside produces an explicit `unknown` line for
the agent instead of silence. The shell wrapper installed by `asbuilt init` adds a second
layer for a missing launcher, import errors and interpreter crashes (see install._cmd).
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..config import Config

DEADLINE_S = 15
UNKNOWN_CONTEXT = "asbuilt: freshness check failed to run ({why}). Treat any vault note you read as UNVERIFIED."


def read_input() -> dict[str, Any]:
    try:
        given = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return {}
    return given if isinstance(given, dict) else {}


def _answer(event: str, context: str) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}})


def unknown(e: Exception) -> str:
    """What an agent is told when the check could not run: all of the message, because the commands that put it right are at its end."""
    return UNKNOWN_CONTEXT.format(why=f"{type(e).__name__}: {e}"[:1000])


def emit(event: str, context: str) -> None:
    print(_answer(event, context))


@contextlib.contextmanager
def deadline(event: str, seconds: int | None = None) -> Iterator[None]:
    """Answer `unknown` and end the process if the hook takes longer than `seconds`, or DEADLINE_S. The process ends where it happens to
    be, so this is for hooks that only read: never for the gate, or anything that writes records or waits for their lock.
    Only the main thread can do this, and only where there is such a signal (not on Windows); elsewhere there is no deadline."""
    if not hasattr(signal, "SIGALRM") or threading.current_thread() is not threading.main_thread():
        yield
        return
    seconds = seconds or DEADLINE_S
    answer = (_answer(event, UNKNOWN_CONTEXT.format(why=f"timed out after {seconds}s")) + "\n").encode()

    def _timeout(_signum: int, _frame: FrameType | None) -> None:
        try:
            os.write(1, answer)  # not print(): the signal may have come in the middle of one
        finally:
            os._exit(0)

    since = time.monotonic()
    before = signal.signal(signal.SIGALRM, _timeout)
    theirs = signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)  # left armed, it ends whatever process called the hook as a function: a test run
        signal.signal(signal.SIGALRM, signal.SIG_DFL if before is None else before)
        if theirs:  # there is one alarm, and whoever called had set it
            signal.alarm(max(1, theirs - int(time.monotonic() - since)))


def repo_root(cwd: str | None) -> Path:
    from .. import gitx
    p = Path(cwd or os.getcwd())
    return Path(gitx.run(p, "rev-parse", "--show-toplevel").strip())


def vault_rel_for(repo: Path, cfg: Config | None = None) -> str | None:
    """The vault path, from ASBUILT_VAULT or the repository's config.json (`cfg`: from these settings)."""
    from .. import config
    vault = os.environ.get("ASBUILT_VAULT") or (cfg or config.load(repo)).vault
    if not vault and cfg is None:  # a sparse checkout may leave the settings out, and that isn't a project without a vault
        from ..workspace import staged_config
        vault = staged_config(repo).vault
    here = config.vault_path(repo, vault) if vault else None
    old = os.environ.get("LIVEDOCS_VAULT")
    if old and not os.environ.get("ASBUILT_VAULT"):
        try:
            same = config.vault_path(repo, old) == here
        except config.ConfigError:  # a path outside the repository, and that message doesn't name the variable
            same = False
        if not same:  # it was meant to be checked, and wouldn't be
            raise config.ConfigError("LIVEDOCS_VAULT is no longer read. Call it ASBUILT_VAULT")
    return here


def in_vault(path: str, repo: Path, vault_rel: str) -> str | None:
    """Vault-relative note path if `path` is a markdown note inside the vault, else None."""
    from .. import config, gitx
    try:
        note = config.inside(repo / vault_rel, Path(path).resolve())
    except (ValueError, OSError):
        return None
    if not note or not note.endswith(".md") or config.in_hidden(note):
        return None
    return gitx.spelled(repo, vault_rel, [note])[note]
