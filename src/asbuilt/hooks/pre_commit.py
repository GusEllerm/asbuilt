"""git pre-commit: block the commit while a staged code change leaves a note CHANGED or BROKEN (D11).

Checks the *index*: a checkout-index snapshot is what drift and the checker read, so an unstaged fix
doesn't count and an unstaged code change doesn't flag. Mechanically benign reports (comment-only
edits, verified moves, 'class changed elsewhere') are auto-acked with a recorded reason. Every stamp is
made in the snapshot, from the staged text, and copied back with drift.lock at the end. A note nothing
can be said about (`unknown`: never stamped, or binding nothing) never blocks; a check that could not
run does.

With `"gate": "branch"` in the config, a commit on another branch than the default one lists the notes that
wait instead of blocking (P46): the branch is asked once, by `asbuilt ack` or by `asbuilt verify` in CI.
"""

from __future__ import annotations

import functools
import sys
from pathlib import Path

from .. import names
from . import repo_root, vault_rel_for


def _stamp_staged_notes(repo: Path, snap: Path, vault_rel: str, staged: list[str], index) -> tuple[list, bool]:
    """Stamp every staged vault note whose staged text no stamp covers. Returns what was stamped, and
    whether the records changed (dropping a deleted note's changes them too)."""
    from .. import stamp as stp, stamps as st
    prefix = f"{vault_rel}/"
    notes = [p[len(prefix):] for p in staged if p.startswith(prefix) and p.endswith(".md")
             and not p[len(prefix):].startswith(names.HIDDEN)]
    if not notes:
        return [], False
    all_stamps = st.load(snap / vault_rel)
    done: list[stp.StampResult] = []
    gone = 0  # deleted or renamed notes whose stamps and bindings were dropped
    for note in notes:
        p = snap / vault_rel / note
        if not p.exists():  # deleted, or renamed: the new name is stamped as its own note
            if all_stamps.for_note(note):
                stp.forget(snap, vault_rel, note)
                gone += 1
            continue
        text_hash = st.note_hash(p.read_text(encoding="utf-8"))
        if any(s.note_hash == text_hash for s in all_stamps.for_note(note)):
            continue
        try:
            done.append(stp.stamp(snap, vault_rel, note, by="pre-commit", idx=index()))
        except stp.StampError:
            continue
    return done, bool(done or gone)


def _audit(repo: Path, vault_rel: str, staged: list[str], reports) -> None:
    """Untracked audit line per gate run (.asbuilt/cache/precommit.jsonl): a commit that has no
    matching line was made with --no-verify. Used by experiments; harmless in production."""
    import json
    import time
    try:
        p = names.folder(repo / vault_rel) / "cache" / "precommit.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a") as f:
            f.write(json.dumps({"ts": int(time.time()), "staged": staged,
                                "notes": {r.note: r.state for r in reports}}) + "\n")
    except OSError:
        pass


def main() -> int:
    try:
        repo = repo_root(None)
        vault_rel = vault_rel_for(repo)
        return _gate(repo, vault_rel) if vault_rel else 0
    except Exception as e:
        # Fail closed at commit time too, but say so plainly.
        print(f"asbuilt: pre-commit check could not run ({type(e).__name__}: {e}). Commit blocked; use --no-verify to override.")
        return 1


def _gate(repo: Path, vault_rel: str) -> int:
    from .. import affected as af, arrivals, config, drift_io, gitx, stamps as st
    from ..staged import add_command, records, tree
    changed = gitx.changed_files(repo, cached=True)
    # Fast path: no staged note, no staged file any note is bound to and no new name a note was waiting for
    # (site content, an asset) means nothing to stamp or check, so nothing to run, drift included.
    cfg = config.load(repo)
    relevant = [p for p in changed if not config.ignored(repo, p, cfg)]
    prefix = f"{vault_rel}/"
    staged_notes = [p for p in relevant if p.startswith(prefix) and p.endswith(".md")
                    and not p[len(prefix):].startswith(names.HIDDEN)]
    lock_text = gitx.blob_at(repo, "", "drift.lock")  # the staged one, which this commit contains
    lock = drift_io.parse_lock(lock_text) if lock_text is not None else None
    load = functools.cache(lambda: st.load(repo / vault_rel))
    if lock is None and (why := af.records_missing(None, load(), vault_rel)):
        print(f"asbuilt: commit blocked: {why}: git checkout HEAD -- drift.lock")
        return 1
    bound = {t.split("#", 1)[0] for (_d, t) in [*(lock or ()), *drift_io.lock(repo)]}
    waiting = arrivals.notes(repo, relevant, load)
    if not staged_notes and not set(relevant) & bound and not waiting:
        return 0
    with st.writing(repo / vault_rel):
        # An ack that isn't staged would not be in the commit, and the copy back at the end would undo it.
        left_out = sorted(set(records(repo, vault_rel)) & set(gitx.unstaged_files(repo)))
        if left_out:
            print(f"asbuilt: commit blocked: {' and '.join(left_out)} changed since {'they were' if len(left_out) > 1 else 'it was'} "
                  f"staged, so this commit would leave that out. Run: {add_command(repo, vault_rel)}\n"
                  "(or discard the change with git checkout), and commit again.")
            return 1
        try:
            drift_io.binary()
        except drift_io.DriftMissing as e:
            print(f"asbuilt: commit blocked: {e}. (Or commit with --no-verify; CI's asbuilt verify still checks.)")
            return 1
        with tree(repo) as snap:
            if names.folder(snap / vault_rel).name != names.folder(repo / vault_rel).name:
                print(f"asbuilt: the move from {names.OLD_FOLDER}/ to {names.FOLDER}/ is not staged; `git add -A` both, then commit again.")
                return 1
            return _check(repo, snap, vault_rel, changed, waiting, _asks_later(repo, cfg))


def _asks_later(repo: Path, cfg: dict) -> bool:
    """Whether this commit only lists the notes that wait. A detached HEAD is on no branch, so it asks."""
    from .. import gitx
    if cfg.get("gate", "commit") == "commit":
        return False
    if cfg["gate"] != "branch":
        raise ValueError(f'"gate" in config.json is "commit" or "branch", not {cfg["gate"]!r}')
    branch = gitx.run(repo, "symbolic-ref", "--short", "-q", "HEAD", check=False).strip()
    return bool(branch) and branch not in gitx.default_branches(repo)


def _check(repo: Path, snap: Path, vault_rel: str, changed: list[str], waiting: dict[str, list[str]], later: bool) -> int:
    from .. import ack, affected as af, brief, check as ck, render, stamp as stp, stamps as st, symbols as sy
    from ..staged import copy_records, stage_records
    index = functools.cache(lambda: sy.index(snap, "WORKTREE"))  # of the staged tree, for every stamp here
    # Notes being committed are vouched for at this commit: stamp any staged note whose text differs from
    # its last stamp (new notes included), in the snapshot, so it binds exactly the staged content.
    stamped, wrote = _stamp_staged_notes(repo, snap, vault_rel, changed, index)
    mine = {r.stamp.note for r in stamped}
    touched = af.affected_notes(snap, vault_rel, changed)
    late = {n: raws for n, raws in waiting.items() if n not in mine and (snap / vault_rel / n).exists()}
    reports = af.reports(repo, vault_rel, sorted({*touched, *late}), snapshot=snap)
    _audit(repo, vault_rel, changed, reports)
    if failed := af.check_failed(reports):
        print(f"asbuilt: commit blocked: the check could not run ({failed}). "
              "Commit with --no-verify to skip it; CI's asbuilt verify still checks.")
        return 1
    blocking: list[ck.Report] = []
    acked: list[str] = []
    arrived: list[str] = []
    ack_it = lambda note, why, **kw: stp.stamp(snap, vault_rel, note, by="pre-commit", verdict=st.ACK, reason=why, idx=index(), **kw)
    for r in reports:
        benign = ck.mechanically_benign(r)
        if r.note in late and (r.state == ck.FRESH or r.reasons == ["unbound"] or benign):
            s = ack_it(r.note, f"the code it names arrived: {', '.join(late[r.note])}", only_if_changed=not benign)
            now = [raw for raw in late[r.note] if raw in s.stamp.meant()]
            if now and not s.unchanged:
                arrived.append(f"{r.note} ({', '.join(f'`{raw}`' for raw in now)})")
            wrote = wrote or not s.unchanged
        elif r.note not in touched and not any(f.kind == ck.ARRIVED for f in r.findings) or r.state in (ck.FRESH, ck.UNKNOWN, ck.SNAPSHOT):
            continue
        elif not benign:
            blocking.append(r)
        elif not later:  # a branch that is asked once acks once, too
            ack_it(r.note, ck.mechanical_reason(r))
            acked.append(r.note)
    if wrote or acked:
        copy_records(snap, repo, vault_rel)
        stage_records(repo, vault_rel)
    if acked:
        print("asbuilt: auto-acked (benign to the mentioned members): " + ", ".join(acked))
    if stamped:
        print("asbuilt: stamped notes in this commit: " + ", ".join(r.stamp.note for r in stamped))
    if arrived:
        print("asbuilt: this commit adds code these notes already named, and from now on checks them. "
              "Read whether they describe it as it was built: " + "; ".join(arrived))
    for r in stamped:
        for line in stp.ambiguous_lines(r.stamp.note, r.news):
            print(f"asbuilt: {line}" if not line.startswith(" ") else line)
    for note in brief.grown(repo, snap, vault_rel, [r.stamp.note for r in stamped]):
        print(f"asbuilt: {note}")
    if not blocking:
        return 0
    if later:
        print(f"asbuilt: {len(blocking)} note{'s' if len(blocking) > 1 else ''} to reconcile before this branch merges "
              "(edit, or `asbuilt ack`): " + ", ".join(r.note for r in blocking))
        return 0
    print("asbuilt: commit blocked — these notes mention code this commit changes and have not been reconciled:\n")
    for r in blocking:
        print(render.render(r, max_chars=1200, show_warnings=False))
        print()
    print("Edit each note that is now wrong and `git add` it: the commit stamps it. For those still right, say why:\n"
          f"  {ack.command([r.note for r in blocking])}\n"
          "(a different reason for some: name those, then their own -m). Then commit again.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
