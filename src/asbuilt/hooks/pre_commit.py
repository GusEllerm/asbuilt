"""git pre-commit: block the commit while a staged code change leaves a note CHANGED or BROKEN (D11).

Checks the *index*: a checkout-index snapshot is what drift and the checker read, so an unstaged fix
doesn't count and an unstaged code change doesn't flag. Mechanically benign reports (comment-only
edits, verified moves, 'class changed elsewhere') are auto-acked with a recorded reason. Every stamp is
made in the snapshot, from the staged text, and copied back with drift.lock at the end. A note nothing
can be said about (`unknown`: never stamped, or binding nothing) never blocks; a check that could not
run does.
"""

from __future__ import annotations

import contextlib
import functools
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .. import names
from . import repo_root, vault_rel_for


def _records(root: Path, vault_rel: str) -> list[str]:
    from .. import stamps as st
    return ["drift.lock", st.stamps_rel(root, vault_rel)]


def snapshot_index(repo: Path) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="asbuilt-index-"))
    subprocess.run(["git", "-C", str(repo), "checkout-index", "-a", "--prefix", str(tmp) + "/"], check=True)
    # drift roots itself at the nearest .git or existing drift.lock; a snapshot has neither, and
    # without a lock at the root drift writes one next to the note. Seed an empty lock so every
    # binding made here lands at the snapshot root, where it is copied back from.
    lock = tmp / "drift.lock"
    if not lock.exists():
        lock.write_text("version = 1\n")
    config = names.folder(repo).relative_to(repo) / "config.json"
    if not (tmp / config).exists() and (repo / config).exists():  # a clone that keeps it out of git
        (tmp / config).parent.mkdir(exist_ok=True)
        shutil.copy(repo / config, tmp / config)
    return tmp


def _copy_back(repo: Path, snap: Path, vault_rel: str) -> None:
    """The records made in the snapshot become the ones here, and part of the commit."""
    from .. import gitx
    for rel in _records(snap, vault_rel):
        if (snap / rel).exists():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(snap / rel, repo / rel)
            gitx.run(repo, "add", rel)


def _heal(repo: Path, records: list[str], staged: list[str]) -> list[str]:
    """`git commit <path>` runs this hook on an index of its own: the records it stages there reach the
    commit, but the real index keeps the old ones, and the next commit would put those back, dropping the
    stamps just made. Records staged differently from both HEAD and the files here are such leftovers when
    the files here are what HEAD has. Returns what is staged without them."""
    from .. import gitx
    if not gitx.has_head(repo):
        return staged
    stale = [r for r in records if r in staged and (repo / r).exists() and not gitx.paths(repo, "diff", "--name-only", "HEAD", "--", r)]
    for r in stale:
        gitx.run(repo, "add", "--", r)
    return [p for p in staged if p not in stale]


def _left_out(repo: Path, records: list[str]) -> list[str]:
    """Records whose text here is not what is staged."""
    from .. import gitx
    return sorted(set(records) & {*gitx.unstaged_files(repo), *gitx.paths(repo, "ls-files", "--others", "--exclude-standard", "--", *records)})


def _half_moved(repo: Path, vault_rel: str) -> bool:
    """Whether the stamps file moved to the vault's other folder here but not in what is staged."""
    from .. import gitx
    vault = repo / vault_rel
    other = names.OLD_FOLDER if names.folder(vault).name == names.FOLDER else names.FOLDER
    return not (vault / other / "stamps.jsonl").exists() and bool(gitx.paths(repo, "ls-files", "--", f"{vault_rel}/{other}/stamps.jsonl"))


def _stamp_staged_notes(repo: Path, snap: Path, vault_rel: str, staged: list[str], index) -> tuple[list[str], bool, list[str]]:
    """Stamp every staged vault note whose staged text no stamp covers. Returns the notes stamped, whether
    the records changed (dropping a deleted note's changes them too), and the staged notes that have a stamp
    already: an earlier text put back, or `stamp` run by hand, so the check has to compare them."""
    from .. import config, stamp as stp, stamps as st
    prefix = f"{vault_rel}/"
    notes = [p[len(prefix):] for p in staged if p.startswith(prefix) and p.endswith(".md")
             and not p[len(prefix):].startswith(names.HIDDEN)]
    if not notes:
        return [], False, []
    all_stamps = st.load(snap / vault_rel)
    done: list[str] = []
    known: list[str] = []
    gone = {n: s for n in notes if not (snap / vault_rel / n).exists() and (s := all_stamps.latest(n))}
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
        was = next((n for n, s in gone.items() if s.note_hash == text_hash and s.snapshot == record), None)
        if was and not all_stamps.for_note(note):
            stp.renamed(snap, vault_rel, was, note)
            del gone[was]
            continue
        try:
            stp.stamp(snap, vault_rel, note, by="pre-commit", idx=index())
            done.append(note)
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
        p = names.folder(repo / vault_rel) / "cache" / "precommit.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a") as f:
            f.write(json.dumps({"ts": int(time.time()), "staged": staged,
                                "notes": {r.note: r.state for r in reports}}) + "\n")
    except OSError:
        pass


def main() -> int:
    try:
        with contextlib.ExitStack() as held:
            return _gate(held)
    except Exception as e:
        # Fail closed at commit time too, but say so plainly.
        print(f"asbuilt: pre-commit check could not run ({type(e).__name__}: {e}). Commit blocked; use --no-verify to override.")
        return 1


def _gate(held: contextlib.ExitStack) -> int:
    repo = repo_root(None)
    vault_rel = vault_rel_for(repo)
    if not vault_rel:
        if (repo / "drift.lock").exists():
            print("asbuilt: there is no .asbuilt/config.json, so this commit was not checked (run `asbuilt init`)")
        return 0
    from .. import affected as af, check as ck, gitx, stamps as st, stamp as stp, symbols as sy
    records = _records(repo, vault_rel)
    staged = _heal(repo, records, gitx.changed_files(repo, cached=True))
    # git runs hooks from the top of the repository; `:/` makes the printed paths work from where it was called
    add = "git add " + " ".join(shlex.quote((":/" if os.environ.get("GIT_PREFIX") else "") + r) for r in records)
    # Fast path: no staged note and no staged file any note is bound to (site content, an asset, a new
    # file nothing mentions yet) means nothing to stamp or check, so nothing to run, drift included.
    from .. import config, drift_io
    cfg = config.load(repo)
    relevant = [p for p in staged if not config.ignored(repo, p, cfg)]
    prefix = f"{vault_rel}/"
    staged_notes = [p for p in relevant if p.startswith(prefix) and p.endswith(".md")
                    and not p[len(prefix):].startswith(names.HIDDEN)]
    lock_text = gitx.blob_at(repo, "", "drift.lock")  # the staged one, which this commit contains
    lock = drift_io.parse_lock(lock_text) if lock_text is not None else None
    all_stamps = st.load(repo / vault_rel)
    if lock is None and not (repo / "drift.lock").exists() and (why := af.records_missing(None, all_stamps, vault_rel)):
        print(f"asbuilt: commit blocked: {why}: git checkout HEAD -- drift.lock")
        return 1
    bound = {t.split("#", 1)[0] for (_d, t) in [*(lock or ()), *drift_io.lock(repo)]}
    bound = bound.union(*(all_stamps.latest(n).paths() for n in all_stamps.notes()))
    nothing = not staged_notes and not set(relevant) & bound
    if nothing and not set(records) & set(staged):
        return 0
    held.enter_context(st.writing(repo / vault_rel))  # an ack made while this runs waits, or the copy back would undo it
    if _half_moved(repo, vault_rel):
        print(f"asbuilt: commit blocked: the move from {names.OLD_FOLDER}/ to {names.FOLDER}/ is not staged; `git add -A` both, then commit again.")
        return 1
    # An ack that isn't staged would not be in the commit, and the copy back at the end would undo it.
    if left_out := _left_out(repo, records):
        print(f"asbuilt: commit blocked: {' and '.join(left_out)} changed since {'they were' if len(left_out) > 1 else 'it was'} "
              "staged, so this commit would leave that out. "
              + (f"`git commit <path>` commits only what it names: name {' and '.join(records)} too, or `git add` everything and "
                 "commit without a path." if "next-index" in os.environ.get("GIT_INDEX_FILE", "") else
                 f"Run: {add}\n(or discard the change with git checkout), and commit again."))
        return 1
    if nothing:
        return 0
    try:
        drift_io.binary()
    except drift_io.DriftMissing as e:
        print(f"asbuilt: commit blocked: {e}. (Or commit with --no-verify; CI's asbuilt verify still checks.)")
        return 1
    snap = snapshot_index(repo)
    try:
        # Notes being committed are vouched for at this commit: stamp any staged note whose text
        # differs from its last stamp (new notes included). Runs in the index snapshot so it binds
        # exactly the staged content; the resulting lock and stamps are copied back and staged.
        index = functools.cache(lambda: sy.index(snap, "WORKTREE"))  # of the staged tree, for every stamp here
        stamped_now, changed, known = _stamp_staged_notes(repo, snap, vault_rel, staged, index)
        reports = af.reports(repo, vault_rel, sorted({*af.affected_notes(snap, vault_rel, staged), *known}), snapshot=snap)
        _audit(repo, vault_rel, staged, reports)
        failed = next((x for r in reports for x in r.reasons if x.startswith(ck.CHECKER_ERROR)), None)
        if failed:
            print(f"asbuilt: commit blocked: the check could not run ({failed.removeprefix(ck.CHECKER_ERROR + ': ')}). "
                  "Commit with --no-verify to skip it; CI's asbuilt verify still checks.")
            return 1
        blocking: list[ck.Report] = []
        acked: list[str] = []
        for r in reports:
            if r.state in (ck.FRESH, ck.UNKNOWN, ck.SNAPSHOT):
                continue
            if ck.mechanically_benign(r):
                kinds = ", ".join(sorted({f.kind for f in r.findings}))
                stp.stamp(snap, vault_rel, r.note, by="pre-commit", verdict=st.ACK, reason=f"mechanical: {kinds}", idx=index())
                acked.append(r.note)
                continue
            blocking.append(r)
        if not blocking:
            if changed or acked:
                _copy_back(repo, snap, vault_rel)
            if acked:
                print("asbuilt: auto-acked (benign to the mentioned members): " + ", ".join(acked))
            if stamped_now:
                print("asbuilt: stamped notes in this commit: " + ", ".join(stamped_now))
            if skipped := af.unparsed(reports):
                print(f"asbuilt: {skipped}")
            return 0
        from .. import render
        print("asbuilt: commit blocked — these notes mention code this commit changes and have not been reconciled:\n")
        for r in blocking:
            print(render.render(r, max_chars=1200, show_warnings=False))
            print()
        print("Edit each note that is now wrong and `git add` it: the commit stamps it. For one that is still right:")
        for r in blocking:  # an edit that no commit stamped (a merge of two edits) is not an ack
            print(f"  asbuilt stamp {shlex.quote(r.note)}" + ("" if {ck.EDITED, ck.NO_STAMP} & set(r.reasons) else " --ack --reason '<why>'"))
        print(f"Then: {add}, and commit again.")
        return 1
    finally:
        shutil.rmtree(snap, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
