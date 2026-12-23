"""Stop: a non-blocking heads-up listing the notes this task's code changes affect (D11).
Never returns decision: block."""

from __future__ import annotations

import sys

from . import UNKNOWN_CONTEXT, deadline, emit, read_input, repo_root, vault_rel_for

EVENT = "Stop"


def main() -> int:
    with deadline(EVENT):
        return _main()


def _main() -> int:
    try:
        data = read_input()
        if data.get("stop_hook_active"):
            return 0
        repo = repo_root(data.get("cwd"))
        vault_rel = vault_rel_for(repo)
        if not vault_rel:
            return 0
        from .. import affected as af, check as ck
        # A note edited along with the code needs nothing: the commit that contains the edit stamps it.
        reports = [r for r in af.affected(repo, vault_rel, cached=False) if r.reasons != [ck.EDITED]]
        lines = af.summary_lines(reports)
        if not lines:
            return 0
        body = "\n".join(lines[:20]) + ("\n…" if len(lines) > 20 else "")
        emit(EVENT, "asbuilt heads-up: your code changes touch these notes. The commit will ask about each: edit it if "
                    "it is now wrong, or `asbuilt ack <note> ... -m \"<why>\"` if it is still right:\n" + body)
        return 0
    except Exception as e:
        emit(EVENT, UNKNOWN_CONTEXT.format(why=f"{type(e).__name__}: {e}"[:200]))
        return 0


if __name__ == "__main__":
    sys.exit(main())
