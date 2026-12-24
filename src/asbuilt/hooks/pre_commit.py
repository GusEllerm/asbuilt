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

import contextlib
import functools
import os
import posixpath
import sys
from pathlib import Path

from .. import names
from . import repo_root, vault_rel_for


def _stamp_staged_notes(repo: Path, snap: Path, vault_rel: str, staged: list[str], index) -> tuple[list, bool, list[str]]:
    """Stamp every staged vault note whose staged text no stamp covers. Returns what was stamped, whether
    the records changed (dropping a deleted note's changes them too), and the staged notes that have a stamp
    already: an earlier text put back, or `stamp` run by hand, so the check has to compare them."""
    from .. import config, gitx, stamp as stp, stamps as st
    prefix = f"{vault_rel}/"
    notes = [p[len(prefix):] for p in staged if p.startswith(prefix) and p.endswith(".md")
             and not p[len(prefix):].startswith(names.HIDDEN)]
    if not notes:
        return [], False, []
    all_stamps = st.load(snap / vault_rel, as_written=True)  # under the names that this commit may be changing
    done: list[stp.StampResult] = []
    known: list[str] = []
    gone: dict[str, set[str]] = {}  # deleted note → the texts it had, by hash: what a stamp covers, and what HEAD has
    for n in notes:
        if not (snap / vault_rel / n).exists() and (known_as := {s.note_hash for s in all_stamps.for_note(n)}):
            gone[n] = known_as | {st.note_hash(gitx.blob_at(repo, "HEAD", prefix + n) or "")}
    changed = bool(gone)
    for note in notes:
        p = snap / vault_rel / note
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        text_hash, record = st.note_hash(text), config.is_snapshot(snap, note, text)
        if any(s.note_hash == text_hash and s.snapshot == record for s in all_stamps.for_note(note)):
            known.append(note)
            continue
        was = next((n for n, texts in gone.items() if text_hash in texts and (last := all_stamps.latest(n)) and last.snapshot == record), None)
        if was and not all_stamps.for_note(note):
            stp.renamed(snap, vault_rel, was, note)
            del gone[was]
            continue
        try:
            done.append(stp.stamp(snap, vault_rel, note, by="pre-commit", idx=index(), git_repo=repo))
        except stp.StampError:
            continue
    for note in gone:
        stp.forget(snap, vault_rel, note)
    return done, changed or bool(done), known


def _audit(repo: Path, vault_rel: str, staged: list[str], reports) -> None:
    """Untracked audit line per gate run (.asbuilt/cache/precommit.jsonl): a commit that has no
    matching line was made with --no-verify. Used by experiments; harmless in production."""
    import json
    import time
    try:
        p = names.cache(repo / vault_rel) / "precommit.jsonl"
        with p.open("a") as f:
            f.write(json.dumps({"ts": int(time.time()), "staged": staged,
                                "notes": {r.note: r.state for r in reports}}) + "\n")
    except OSError:
        pass


def main() -> int:
    try:
        repo = repo_root(None)
        vault_rel = vault_rel_for(repo)
        if not vault_rel:
            if (repo / "drift.lock").exists():
                print("asbuilt: there is no .asbuilt/config.json, so this commit was not checked (run `asbuilt init`)")
            return 0
        with contextlib.ExitStack() as held:
            return _gate(repo, vault_rel, held)
    except Exception as e:
        # Fail closed at commit time too, but say so plainly.
        print(f"asbuilt: pre-commit check could not run ({type(e).__name__}: {e}). Commit blocked; use --no-verify to override.")
        return 1


def _gate(repo: Path, vault_rel: str, held: contextlib.ExitStack) -> int:
    from .. import affected as af, arrivals, config, drift_io, gitx, staged as sg, stamps as st
    if why := af.two_folders(repo / vault_rel, vault_rel):
        print(f"asbuilt: commit blocked: {why}. Then `git add -A` and commit again.")
        return 1
    # `git add -A` on the other side of the move from livedocs, where the rule that ignored the cache isn't.
    caches = tuple(f"{vault_rel}/{d}/cache/" for d in (names.FOLDER, names.OLD_FOLDER))
    left = [p for p in gitx.changed_files(repo, cached=True) if p.startswith(caches) and gitx.blob_at(repo, "HEAD", p) is None]
    if left:
        gitx.run(repo, "rm", "-q", "--cached", "-f", "--", *left)
        print(f"asbuilt: left asbuilt's cache out of this commit ({posixpath.commonpath(left) if len(left) > 1 else left[0]}): it is this machine's")
        if not gitx.changed_files(repo, cached=True) and not gitx.merging(repo):
            print("asbuilt: nothing else is staged, so there is nothing to commit. (To change only the last commit's message, run it again.)")
            return 1
    changed = sg.heal(repo, vault_rel, gitx.changed_files(repo, cached=True))
    # Fast path: no staged note, no staged file any note is bound to and no new name a note was waiting for
    # (site content, an asset) means nothing to stamp or check, so nothing to run, drift included.
    cfg = config.load(repo)
    relevant = [p for p in changed if not config.ignored(repo, p, cfg)]
    prefix = f"{vault_rel}/"
    staged_notes = [p for p in relevant if p.startswith(prefix) and p.endswith(".md")
                    and not p[len(prefix):].startswith(names.HIDDEN)]
    lock_text = gitx.blob_at(repo, "", "drift.lock")  # the staged one, which this commit contains
    lock = drift_io.parse_lock(lock_text) if lock_text is not None else None
    all_stamps = st.load(repo / vault_rel)
    if lock is None and not (repo / "drift.lock").exists() and (why := af.records_missing(None, all_stamps, vault_rel)):
        print(f"asbuilt: commit blocked: {why}: git checkout HEAD -- drift.lock")
        return 1
    lock = {**drift_io.lock(repo), **(lock or {})}
    bound = af.bound_files(repo, vault_rel, all_stamps, lock)
    waiting = arrivals.notes(repo, vault_rel, relevant, all_stamps, lock)
    nothing = not staged_notes and not set(relevant) & bound and not waiting
    if nothing and not set(sg.records(repo, vault_rel)) & set(changed):
        return 0
    held.enter_context(st.writing(repo / vault_rel))  # an ack made while this runs waits, or the copy back would undo it
    if sg.half_moved(repo, vault_rel):
        print(f"asbuilt: commit blocked: the move from {names.OLD_FOLDER}/ to {names.FOLDER}/ is not staged; `git add -A` both, then commit again.")
        return 1
    # An ack that isn't staged would not be in the commit, and the copy back at the end would undo it.
    if left_out := sg.left_out(repo, vault_rel):
        print(f"asbuilt: commit blocked: {' and '.join(left_out)} changed since {'they were' if len(left_out) > 1 else 'it was'} "
              "staged, so this commit would leave that out. "
              + (f"`git commit <path>` commits only what it names: name {' and '.join(sg.records(repo, vault_rel))} too, or `git add` "
                 "everything and commit without a path." if "next-index" in os.environ.get("GIT_INDEX_FILE", "") else
                 f"Run: {sg.add_command(repo, vault_rel)}\n(or discard the change with git checkout), and commit again."))
        return 1
    if nothing:
        return 0
    try:
        drift_io.binary()
    except drift_io.DriftMissing as e:
        print(f"asbuilt: commit blocked: {e}. (Or commit with --no-verify; CI's asbuilt verify still checks.)")
        return 1
    with sg.tree(repo, vault_rel) as snap:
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


def _waited(repo: Path, snap: Path, vault_rel: str, changed: list[str]) -> list[tuple[str, list[str]]]:
    """Edited notes that waited on changes made before this commit, with those changes: by earlier commits of a
    branch, on the branch being merged, or by a merge since, which no gate saw. The edit, or the merge of
    two, vouches for the whole note, so it must not settle them without a word."""
    from .. import affected as af, check as ck, gitx, stamps as st
    merging = gitx.merging(repo)
    prefix = f"{vault_rel}/"
    edited = [p[len(prefix):] for p in changed if p.startswith(prefix) and p.endswith(".md") and (snap / p).exists()]
    if not merging and edited:
        all_stamps = st.load(repo / vault_rel)
        edited = [n for n in edited if ck.was_waiting(repo, vault_rel, n, all_stamps)]
    out = [(r.note, ck.waited(repo, r, changed, ["HEAD", *merging])) for r in af.reports(repo, vault_rel, edited, snapshot=snap)
           if r.state in (ck.CHANGED, ck.BROKEN) and ck.EDITED in r.reasons and not ck.mechanically_benign(r)]  # a rename settles nothing
    return [(note, targets) for note, targets in out if targets]


def _check(repo: Path, snap: Path, vault_rel: str, changed: list[str], waiting: dict[str, list[str]], later: bool) -> int:
    from .. import ack, affected as af, arrivals, brief, check as ck, render, stamp as stp, symbols as sy
    from ..staged import copy_records, stage_records
    index = functools.cache(lambda: sy.index(snap, "WORKTREE"))  # of the staged tree, for every stamp here
    settled = _waited(repo, snap, vault_rel, changed)
    # Notes being committed are vouched for at this commit: stamp any staged note whose text differs from
    # its last stamp (new notes included), in the snapshot, so it binds exactly the staged content.
    stamped, wrote, known = _stamp_staged_notes(repo, snap, vault_rel, changed, index)
    mine = {r.stamp.note for r in stamped}
    touched = {*af.affected_notes(snap, vault_rel, changed), *known}
    late = {n: raws for n, raws in waiting.items() if n not in mine and (snap / vault_rel / n).exists()}
    reports = af.reports(repo, vault_rel, sorted({*touched, *late}), snapshot=snap)
    _audit(repo, vault_rel, changed, reports)
    if failed := af.check_failed(reports):
        print(f"asbuilt: commit blocked: the check could not run ({failed}). "
              "Commit with --no-verify to skip it; CI's asbuilt verify still checks.")
        return 1
    blocking: list[ck.Report] = []
    acked: list[ck.Report] = []
    arrived: dict[str, list[str]] = {}
    told: list[str] = [line for r in stamped for line in stp.said(r)]
    ack_it = lambda note, why, **kw: stp.vouch(snap, vault_rel, note, by="pre-commit", reason=why, idx=index(), git_repo=repo, **kw)
    for r in reports:
        benign = ck.mechanically_benign(r)
        if r.note in late and (af.needs_nobody(r) or r.reasons == [ck.EDITED] or benign):
            s = ack_it(r.note, f"the code it names arrived: {', '.join(late[r.note])}", only_if_changed=not benign)
            now = [raw for raw in late[r.note] if raw in s.stamp.meant()]
            if not s.unchanged:
                wrote = True
                told += stp.said(s)
                if now:
                    arrived[r.note] = now
        elif r.note not in touched and not any(f.kind == ck.ARRIVED for f in r.findings) or r.state in (ck.FRESH, ck.UNKNOWN, ck.SNAPSHOT):
            continue
        elif not benign:
            blocking.append(r)
        elif not later:  # a branch that is asked once acks once, too
            told += stp.said(ack_it(r.note, ck.mechanical_reason(r)))
            acked.append(r)
    if blocking and not later:  # and nothing is written: the commit that passes makes these stamps again
        print("asbuilt: commit blocked — these notes mention code this commit changes and have not been reconciled:\n")
        for r in blocking:
            print(render.render(r, max_chars=1200, show_warnings=False))
            print()
        print("Edit each note that is now wrong and `git add` it: the commit stamps it. For those still right, say why:\n"
              f"  {ack.command([r.note for r in blocking])}\n"
              "(a different reason for some: name those, then their own -m). Then commit again.")
        return 1
    if wrote or acked:
        copy_records(snap, repo, vault_rel)
        stage_records(repo, vault_rel)
    if acked:
        print("\n".join("asbuilt: auto-acked, because " + line for line in ck.let_through(acked)))
    if stamped:
        print("asbuilt: stamped notes in this commit: " + ", ".join(r.stamp.note for r in stamped))
    if arrived:
        print("asbuilt: the code these notes already named is here, and from now on they are checked. "
              "Read whether they describe it as it was built: " + arrivals.line(arrived))
    for note, targets in settled:
        print(f"asbuilt: {note} was waiting on {', '.join(targets)}, and its edit counts as the answer. If you did not read it against "
              "that code, do it now.")
    for line in told:
        print(f"asbuilt: {line}" if not line.startswith(" ") else line)
    for note in brief.grown(repo, snap, vault_rel, [r.stamp.note for r in stamped]):
        print(f"asbuilt: {note}")
    if skipped := af.unparsed(reports):
        print(f"asbuilt: {skipped}")
    if blocking:
        print(f"asbuilt: {len(blocking)} note{'s' if len(blocking) > 1 else ''} to reconcile before this branch merges "
              "(edit, or `asbuilt ack`): " + ", ".join(r.note for r in blocking))
    return 0


if __name__ == "__main__":
    sys.exit(main())
