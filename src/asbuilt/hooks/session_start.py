"""SessionStart: the brief, for a session that starts with nothing (`init --brief-hook`). One that is resumed, forked or compacted has its
context, or a summary of it, and gets nothing."""

from __future__ import annotations

import sys
from pathlib import Path

from . import deadline, emit, read_input, repo_root, unknown, vault_rel_for

EVENT = "SessionStart"
MAX_CHARS = 9_500  # Claude Code takes 10,000, and of more than that it shows the agent the first 2,000
DEADLINE_S = 20  # more than the other hooks have: this one checks all of the vault, and once a session
AUDIT_TIMEOUT_S = 11.0  # well before the deadline, so that a slow drift costs the check of the notes and not the brief


def main() -> int:
    with deadline(EVENT, seconds=DEADLINE_S):
        return _main()


def _main() -> int:
    try:
        data = read_input()
        if data.get("source") not in (None, "", "startup", "clear"):  # the matcher says so too, but the settings are the user's
            return 0
        from .. import gitx
        try:
            repo = repo_root(data.get("cwd"))
        except gitx.GitError:
            here = Path(data.get("cwd") or ".").resolve()
            if any((p / ".git").exists() for p in (here, *here.parents)):  # git has a reason of its own, such as who owns the folder
                raise
            return 0
        vault_rel = vault_rel_for(repo)
        if not vault_rel:
            return 0
        from .. import brief
        emit(EVENT, brief.brief(repo, vault_rel, max_chars=MAX_CHARS, audit_timeout=AUDIT_TIMEOUT_S))
        return 0
    except Exception as e:  # fail closed
        emit(EVENT, unknown(e))
        return 0


if __name__ == "__main__":
    sys.exit(main())
