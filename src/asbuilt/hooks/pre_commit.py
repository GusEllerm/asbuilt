"""git pre-commit: block the commit while a staged code change leaves a note CHANGED or BROKEN (D11).

Checks the *index*: a checkout-index snapshot is what drift and the checker read, so an unstaged fix
doesn't count and an unstaged code change doesn't flag. Mechanically benign reports (comment-only
edits, verified moves, 'class changed elsewhere') are auto-acked with a recorded reason. Every stamp is
made in the snapshot, from the staged text, and copied back with drift.lock at the end. A note nothing
can be said about (`unknown`: never stamped, or binding nothing) never blocks; a check that could not
run does.

With `"gate": "branch"` in the config, a commit on another branch than the default one lists the notes that
wait instead of blocking (P46): the branch is asked once, by `asbuilt ack` or by `asbuilt verify` in CI.

An edit vouches for the whole note, and whoever made it may not have read the rest. With `"untouched": "ask"` a commit that edits
a note and changes code stops once (P55), for the lines that the edit left as they were and that name that code. What it was stopped for is
in git's own folder for the checkout, so the same commit passes the second time.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .. import config
from . import repo_root, vault_rel_for

if TYPE_CHECKING:
    from ..audit import Index
    from ..checker import Report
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
        text = st.read_note(ws.vault, note)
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
    return [p[len(prefix):] for p in paths if p.startswith(prefix) and p.endswith(".md") and not p[len(prefix):].startswith(config.HIDDEN)]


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
        return _gate(repo, vault_rel, cfg)
    except Exception as e:
        # Fail closed at commit time too, but say so plainly.
        print(f"asbuilt: pre-commit check could not run ({type(e).__name__}: {e}). Commit blocked; use --no-verify to override.")
        return 1


def _gate(repo: Path, vault_rel: str, cfg: Config) -> int:
    from .. import gitx, stamps as st
    from ..workspace import RecordStore, Workspace
    st.refuse_old(repo / vault_rel, staged=gitx.tracked(repo, f"{vault_rel}/{config.OLD_FOLDER}/stamps.jsonl"))
    changed = gitx.changed_files(repo, cached=True)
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


class CheckFailed(RuntimeError):
    """The check could not run, so nothing says how the notes stand."""


Untouched = dict[str, list[int]]  # note → its lines that name code this commit changes, and that the edit left as they were
Shown = set[tuple[str, ...]]  # what those are about: the note, the target, the name in it, and a hash of its file as it is staged


def _edits(session: SnapshotSession, changed: list[str], code: CodeView, index: Index) -> tuple[list[tuple[str, list[str]]], Untouched, Shown]:
    """What the notes that this commit edits leave open, asked before anything is stamped: afterwards each of them is as the code is.

    First those that waited on changes made before this commit, with those changes: by earlier commits of a branch, on the branch being
    merged, or by a merge since, which no gate saw. The edit, or the merge of two, vouches for the whole note, so it must not settle
    them without a word. Then, if the project asks for it, the lines of each that the edit left although they name code that changes."""
    from .. import audit as au, checker as ck, gitx
    ws, records = session.ws, session.records
    merging = gitx.merging(ws.git_root)
    prefix = ws.doc("")
    edited = [p[len(prefix):] for p in changed if p.startswith(prefix) and p.endswith(".md") and (ws.files_root / p).exists()]
    waiting = edited if merging else [n for n in edited if ck.was_waiting(records, n, code)]
    asked = [n for n in edited if _is_asked(session, n)] if ws.config.untouched == "ask" and {*changed} - {ws.doc(n) for n in edited} else []
    reports = au.reports(records, [*waiting, *(n for n in asked if n not in waiting)], compare_edited=True, code=code, index=index)
    if asked and (failed := au.check_failed(reports)):
        raise CheckFailed(failed)
    those = [r for r in reports if ck.classify_report(r) is ck.ReportDisposition.ACTIONABLE and ck.EDITED in r.reasons]  # a rename settles nothing
    settled = [(r.note, targets) for r in those if r.note in waiting and (targets := ck.waited(ws.git_root, r, changed, ["HEAD", *merging]))]
    return settled, *_untouched(session, [r for r in those if r.note in asked], {*changed})


def _is_asked(session: SnapshotSession, note: str) -> bool:
    """Whether the lines of a note that an edit leaves have to be true: it is no dated record, and somebody stamped it before."""
    from .. import stamps as st
    ws = session.ws
    return not (config.in_hidden(note) or ws.ignored(ws.doc(note))) and bool(session.records.stamps.for_note(note)) \
        and not ws.is_snapshot(note, st.read_note(ws.vault, note))


def _untouched(session: SnapshotSession, reports: list[Report], changed: set[str]) -> tuple[Untouched, Shown]:
    """Of notes that this commit edits: the lines that name code which it changes, in blocks (a paragraph, an item, a row) that the edit
    left as they were."""
    from .. import checker as ck, gitx, vault as vt
    ws = session.ws
    lines: Untouched = {}
    about: Shown = set()
    for r in reports:
        was = gitx.blob_bytes(ws.git_root, "HEAD", ws.doc(r.note))
        if was is None or r.stamp is None:  # a note that is new here has nothing that was left
            continue
        text = (ws.vault / r.note).read_text(encoding="utf-8", errors="replace")
        blocks, touched = vt.block_spans(text), vt.touched_blocks(was.decode("utf-8", "replace"), text)
        for f in r.findings:
            if f.kind in ck.MECHANICAL_KINDS or f.path not in changed:
                continue
            if left := [n for n in ck.finding_lines(text, r.stamp, f) if next((b for b in blocks if b[0] <= n <= b[1]), None) not in touched]:
                lines[r.note] = sorted({*lines.get(r.note, ()), *left})
                now = ws.files_root / f.path
                about.add((r.note, f.target, f.qualname, hashlib.sha256(now.read_bytes()).hexdigest() if now.is_file() else ""))
    return lines, about


def _marker(repo: Path) -> Path:
    """Where it is kept what a commit was stopped for. No part of the repository, because it says nothing about the notes: only that
    somebody was told, here and on top of this commit."""
    from .. import gitx
    return gitx.git_dir(repo) / "asbuilt-untouched.json"


def _shown(marker: Path, head: str) -> Shown:
    """What a commit on top of `head` was already stopped for. If nothing can be read there, nobody was told."""
    try:
        said = json.loads(marker.read_bytes())
        return {tuple(x) for x in said["shown"]} if said["head"] == head else set()
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return set()


def _name_them(lines: Untouched) -> tuple[str, str]:
    """`Lines 7, 13 and 51 of A.md name code that this commit changes, and …`, and what to do about them."""
    def listed(xs: list[str]) -> str:
        return " and ".join(filter(None, (", ".join(xs[:-1]), xs[-1])))

    one, notes = sum(map(len, lines.values())) == 1, len(lines)
    where = listed([f"line{'s' if len(ns) > 1 else ''} {listed([*map(str, ns)])} of {note}" for note, ns in sorted(lines.items())])
    return (f"{where} name{'s' if one else ''} code that this commit changes, and your edit{'s' if notes > 1 else ''} left "
            f"{'it as it was' if one else 'them as they were'}.",
            f"Check {'it' if one else 'each of them'} against the code as it is now.")


def _could_not_run(why: str) -> int:
    print(f"asbuilt: commit blocked: the check could not run ({why}). Commit with --no-verify to skip it; CI's asbuilt verify still checks.")
    return 1


def _check(session: SnapshotSession, changed: list[str], waiting: dict[str, list[str]], later: bool) -> int:
    from .. import ack, arrivals, audit as au, brief, checker as ck, gitx, render, stamp as stp, writer
    from ..checker import ReportDisposition as Is
    from ..moves import CodeView
    repo, snap, vault_rel = session.ws.git_root, session.ws.files_root, session.ws.vault_rel
    twice = session.records.one_name()
    for other, note in twice.items():  # `waiting` was looked up by the names that the records had
        if raws := waiting.pop(other, None):
            waiting[note] = sorted({*waiting.get(note, ()), *raws})
    index, code = au.indexed(session.records), CodeView(session.ws)  # of the staged tree, for every report and stamp here
    try:
        settled, untouched, about = _edits(session, changed, code, index)
    except CheckFailed as e:
        return _could_not_run(str(e))
    # Notes being committed are vouched for at this commit: stamp any staged note whose text differs from
    # its last stamp (new notes included), in the snapshot, so it binds exactly the staged content.
    stamped, wrote, known = _stamp_staged_notes(session, changed, index, code)
    mine = {r.stamp.note for r in stamped}
    touched = {*au.affected_notes(session.records, changed), *known}
    late = {n: raws for n, raws in waiting.items() if n not in mine and (snap / vault_rel / n).exists()}
    reports = au.reports(session.records, sorted({*touched, *late}), compare_edited=True, code=code, index=index)
    if failed := au.check_failed(reports):
        return _could_not_run(failed)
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
    if untouched:
        where, check = _name_them(untouched)
        marker, head = _marker(repo), gitx.head(repo)
        if later:
            told.append(f"{where} {check}")
        elif not about <= _shown(marker, head):
            try:  # first of all: a stop that isn't written down would come back every time
                writer.replace_file(marker, json.dumps({"head": head, "shown": sorted(about)}).encode())
            except OSError as e:
                told.append(f"{where} {check} The commit isn't stopped for them, because {marker} can't be written ({e})")
            else:
                session.discard()
                print(f"asbuilt: commit stopped, once. {where[0].upper()}{where[1:]}\n\n{check} Correct what is wrong and `git add` "
                      f"{'each note that you change' if len(untouched) > 1 else 'the note'}, and leave what is right as it is. "
                      "Then commit again, also if nothing was wrong.")
                return 1
    if twice or wrote or acked:
        session.commit_records()
    if session.ws.config.untouched == "ask":
        with contextlib.suppress(OSError):  # it holds for this commit only, and says which that is
            _marker(repo).unlink(missing_ok=True)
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
