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

import os
import posixpath
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .. import names
from . import repo_root, vault_rel_for

if TYPE_CHECKING:
    from ..audit import Index
    from ..config import Config
    from ..moves import CodeView
    from ..stamp import StampResult
    from ..symbols import SymbolIndex
    from ..workspace import RecordStore, SnapshotSession


def _stamp_staged_notes(session: SnapshotSession, staged: list[str], index: Callable[[], SymbolIndex],
                        code: CodeView) -> tuple[list[StampResult], bool, list[str]]:
    """Stamp every staged vault note whose staged text no stamp covers. Returns what was stamped, whether
    the records changed (dropping a deleted note's changes them too), and the staged notes that have a stamp
    already: an earlier text put back, or `stamp` run by hand, so the check has to compare them."""
    from .. import gitx, stamp as stp, stamps as st
    ws, records = session.ws, session.records
    notes = _notes_in(staged, ws.vault_rel)
    if not notes:
        return [], False, []
    all_stamps = st.load(ws.vault, as_written=True)  # under the names that this commit may be changing
    done: list[StampResult] = []
    known: list[str] = []
    gone: dict[str, set[str]] = {}  # deleted note → the texts it had, by hash: what a stamp covers, and what HEAD has
    for n in notes:
        if not (ws.vault / n).exists() and (known_as := {s.note_hash for s in all_stamps.for_note(n)}):
            gone[n] = known_as | {st.note_hash(gitx.blob_at(ws.git_root, "HEAD", ws.doc(n)) or "")}
    changed = bool(gone)
    for note in notes:
        p = ws.vault / note
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        text_hash, dated = st.note_hash(text), ws.is_snapshot(note, text)
        if any(s.note_hash == text_hash and s.snapshot == dated for s in all_stamps.for_note(note)):
            known.append(note)
            continue
        was = next((n for n, texts in gone.items() if text_hash in texts and (last := all_stamps.latest(n)) and last.snapshot == dated), None)
        if was and not all_stamps.for_note(note):
            records.rename(was, note)
            del gone[was]
            continue
        try:
            done.append(stp.stamp(ws.files_root, ws.vault_rel, note, by="pre-commit", idx=index(), records=records, code=code))
        except stp.StampError:
            continue
    for note in gone:
        records.forget(note)
    return done, changed or bool(done), known


def _notes_in(paths: list[str], vault_rel: str) -> list[str]:
    """Which of these are notes of the vault, by their path in it."""
    prefix = f"{vault_rel}/"
    return [p[len(prefix):] for p in paths if p.startswith(prefix) and p.endswith(".md") and not p[len(prefix):].startswith(names.HIDDEN)]


def main() -> int:
    try:
        from ..workspace import staged_config
        repo = repo_root(None)
        cfg = staged_config(repo)  # what the commit has: an edit of the settings that isn't staged can't switch the gate off
        vault_rel = vault_rel_for(repo, cfg)
        if not vault_rel:
            if (repo / "drift.lock").exists():
                print("asbuilt: there is no .asbuilt/config.json, so this commit was not checked (run `asbuilt init`)")
            return 0
        names.take_cache(repo / vault_rel)
        return _gate(repo, vault_rel, cfg)
    except Exception as e:
        # Fail closed at commit time too, but say so plainly.
        print(f"asbuilt: pre-commit check could not run ({type(e).__name__}: {e}). Commit blocked; use --no-verify to override.")
        return 1


def _gate(repo: Path, vault_rel: str, cfg: Config) -> int:
    from .. import gitx
    from ..workspace import RecordStore, Workspace
    if names.leftover(repo / vault_rel) is not None:
        from ..audit import two_folders
        print(f"asbuilt: commit blocked: {two_folders(repo / vault_rel, vault_rel)}. Then `git add -A` and commit again.")
        return 1
    changed = gitx.changed_files(repo, cached=True)
    # `git add -A` on the other side of the move from livedocs, where the rule that ignored the cache isn't.
    caches = tuple(f"{vault_rel}/{d}/cache/" for d in (names.FOLDER, names.OLD_FOLDER))
    left = [p for p in changed if p.startswith(caches) and gitx.blob_at(repo, "HEAD", p) is None]
    if left:
        gitx.run(repo, "rm", "-q", "--cached", "-f", "--", *left)
        print(f"asbuilt: left asbuilt's cache out of this commit ({posixpath.commonpath(left) if len(left) > 1 else left[0]}): it is this machine's")
        changed = gitx.changed_files(repo, cached=True)
        if not changed and not gitx.merging(repo):
            print("asbuilt: nothing else is staged, so there is nothing to commit. (To change only the last commit's message, run it again.)")
            return 1
    if not changed:
        return 0  # the commit has what the last one had
    records = RecordStore(Workspace(repo, repo, vault_rel, cfg))
    if _unrelated(records, changed):
        return 0
    # From here on another command could undo what this one goes by: an ack that is made while this runs waits, or the copy
    # back at the end would drop it. So all of it is read again, too.
    with records.writing():
        return _look(records)


def _staged_lock(repo: Path) -> dict[tuple[str, str], str] | None:
    """drift.lock as this commit has it."""
    from .. import drift_io, gitx
    text = gitx.blob_at(repo, "", "drift.lock")
    return drift_io.parse_lock(text) if text is not None else None


def _unrelated(records: RecordStore, changed: list[str]) -> bool:
    """Whether a commit of these files has nothing to do with the notes or their records, so that it needn't wait for whoever
    writes those. With `git commit -a` or `git commit <path>` waiting does harm: git keeps the index to itself meanwhile, and an `ack`
    that this waits for can't stage what it acked.

    Read without the lock, and it writes nothing. True is certain enough: every binding is in drift.lock, in the staged one or in the
    note's stamp at any moment of a write, and one that is only being made could as well come after this commit. False says
    nothing, not even that something is wrong: drift may be halfway through writing drift.lock. `_look` finds out."""
    from .. import arrivals, drift_io, staged as sg, stamps as st
    ws = records.ws
    repo, vault_rel = ws.git_root, ws.vault_rel
    relevant = [p for p in changed if not ws.ignored(p)]
    if set(sg.records(repo, vault_rel)) & set(changed) or _notes_in(relevant, vault_rel):
        return False
    try:
        staged_lock = _staged_lock(repo)
        if staged_lock is None and not (repo / "drift.lock").exists():
            return False
        lock = {**records.lock, **(staged_lock or {})}
        return not set(relevant) & records.bound_files(lock) and not arrivals.notes(repo, vault_rel, relevant, records.stamps, lock, ws.config)
    except (drift_io.DriftError, st.Unreadable, OSError):
        return False


def _look(records: RecordStore) -> int:
    """The gate, for a commit that may have to do with the notes, with the lock held."""
    from .. import arrivals, audit as au, drift_io, gitx, staged as sg
    from ..workspace import SnapshotSession
    ws = records.ws
    repo, vault_rel = ws.git_root, ws.vault_rel
    changed = sg.heal(repo, vault_rel, gitx.changed_files(repo, cached=True))
    # Fast path: no staged note, no staged file any note is bound to and no new name a note was waiting for
    # (site content, an asset) means nothing to stamp or check, so nothing to run, drift included.
    relevant = [p for p in changed if not ws.ignored(p)]
    staged_lock = _staged_lock(repo)
    if staged_lock is None and not (repo / "drift.lock").exists() and (why := au.records_missing(None, records.stamps, vault_rel)):
        print(f"asbuilt: commit blocked: {why}: git checkout HEAD -- drift.lock")
        return 1
    lock = {**records.lock, **(staged_lock or {})}
    waiting = arrivals.notes(repo, vault_rel, relevant, records.stamps, lock, ws.config)
    nothing = not _notes_in(relevant, vault_rel) and not set(relevant) & records.bound_files(lock) and not waiting
    if nothing and not set(sg.records(repo, vault_rel)) & set(changed):
        return 0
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
        drift_io.binary(repo)
    except drift_io.DriftMissing as e:
        print(f"asbuilt: commit blocked: {e}. (Or commit with --no-verify; CI's asbuilt verify still checks.)")
        return 1
    with SnapshotSession(records, seed_records_from_repo=False) as session:
        return _check(session, changed, waiting, _asks_later(repo, ws.config))


def _asks_later(repo: Path, cfg: Config) -> bool:
    """Whether this commit only lists the notes that wait. A detached HEAD is on no branch, so it asks."""
    from .. import gitx
    if cfg.gate == "commit":
        return False
    branch = gitx.run(repo, "symbolic-ref", "--short", "-q", "HEAD", check=False).strip()
    return bool(branch) and branch not in gitx.default_branches(repo)


def _waited(session: SnapshotSession, changed: list[str], code: CodeView, index: Index) -> list[tuple[str, list[str]]]:
    """Edited notes that waited on changes made before this commit, with those changes: by earlier commits of a
    branch, on the branch being merged, or by a merge since, which no gate saw. The edit, or the merge of
    two, vouches for the whole note, so it must not settle them without a word."""
    from .. import audit as au, checker as ck, gitx
    repo = session.ws.git_root
    merging = gitx.merging(repo)
    prefix = session.ws.doc("")
    edited = [p[len(prefix):] for p in changed if p.startswith(prefix) and p.endswith(".md") and (session.ws.files_root / p).exists()]
    if not merging:
        edited = [n for n in edited if ck.was_waiting(session.records, n, code)]
    out = [(r.note, ck.waited(repo, r, changed, ["HEAD", *merging])) for r in au.reports(session.records, edited, compare_edited=True, code=code, index=index)
           if ck.classify_report(r) is ck.ReportDisposition.ACTIONABLE and ck.EDITED in r.reasons]  # a rename settles nothing
    return [(note, targets) for note, targets in out if targets]


def _check(session: SnapshotSession, changed: list[str], waiting: dict[str, list[str]], later: bool) -> int:
    from .. import ack, arrivals, audit as au, brief, checker as ck, render, stamp as stp
    from ..checker import ReportDisposition as Is
    from ..moves import CodeView
    repo, snap, vault_rel = session.ws.git_root, session.ws.files_root, session.ws.vault_rel
    index, code = au.indexed(session.records), CodeView(session.ws)  # of the staged tree, for every report and stamp here
    settled = _waited(session, changed, code, index)
    # Notes being committed are vouched for at this commit: stamp any staged note whose text differs from
    # its last stamp (new notes included), in the snapshot, so it binds exactly the staged content.
    stamped, wrote, known = _stamp_staged_notes(session, changed, index, code)
    mine = {r.stamp.note for r in stamped}
    touched = {*au.affected_notes(session.records, changed), *known}
    late = {n: raws for n, raws in waiting.items() if n not in mine and (snap / vault_rel / n).exists()}
    reports = au.reports(session.records, sorted({*touched, *late}), compare_edited=True, code=code, index=index)
    if failed := au.check_failed(reports):
        print(f"asbuilt: commit blocked: the check could not run ({failed}). "
              "Commit with --no-verify to skip it; CI's asbuilt verify still checks.")
        return 1
    blocking: list[ck.Report] = []
    acked: list[ck.Report] = []
    arrived: dict[str, list[str]] = {}
    told: list[str] = [line for r in stamped for line in stp.said(r)]

    def ack_it(note: str, why: str, only_if_changed: bool = False) -> StampResult:
        return stp.vouch(session.records, note, by="pre-commit", reason=why, idx=index(), only_if_changed=only_if_changed, code=code)

    for r in reports:
        kind = ck.classify_report(r)
        # An edit past the gate has nobody's word yet, and with a file that can't be read it can't have the gate's.
        if r.note in late and (kind.holds and ck.EDITED not in r.reasons or kind in (Is.UNCOVERED, Is.BENIGN)):
            s = ack_it(r.note, f"the code it names arrived: {', '.join(late[r.note])}", only_if_changed=kind is not Is.BENIGN)
            now = [raw for raw in late[r.note] if raw in s.stamp.meant()]
            if not s.unchanged:
                wrote = True
                told += stp.said(s)
                if now:
                    arrived[r.note] = now
        elif r.note not in touched and not any(f.kind == ck.ARRIVED for f in r.findings) or kind not in (Is.ACTIONABLE, Is.BENIGN):
            continue
        elif kind is Is.ACTIONABLE:
            blocking.append(r)
        elif not later:  # a branch that is asked once acks once, too
            told += stp.said(ack_it(r.note, ck.mechanical_reason(r)))
            acked.append(r)
    if blocking and not later:
        session.discard()  # the commit that passes makes these stamps again
        print("asbuilt: commit blocked — these notes mention code this commit changes and have not been reconciled:\n")
        for r in blocking:
            print(render.render(r, max_chars=1200, show_warnings=False))
            print()
        print("Edit each note that is now wrong and `git add` it: the commit stamps it. For those still right, say why:\n"
              f"  {ack.command([r.note for r in blocking])}\n"
              "(a different reason for some: name those, then their own -m). Then commit again.")
        return 1
    if wrote or acked:
        session.commit_records()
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
    for note in brief.grown(repo, snap, vault_rel, [r.stamp.note for r in stamped], session.ws.config.memory):
        print(f"asbuilt: {note}")
    if skipped := au.unparsed(reports):
        print(f"asbuilt: {skipped}")
    if blocking:
        print(f"asbuilt: {len(blocking)} note{'s' if len(blocking) > 1 else ''} to reconcile before this branch merges "
              "(edit, or `asbuilt ack`): " + ", ".join(r.note for r in blocking))
    return 0


if __name__ == "__main__":
    sys.exit(main())
