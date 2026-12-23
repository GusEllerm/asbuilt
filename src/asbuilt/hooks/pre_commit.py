"""git pre-commit: block the commit while a staged code change leaves a note CHANGED or BROKEN (D11).

Checks the *index*: a checkout-index snapshot is what drift and the checker read, so an unstaged fix
doesn't count and an unstaged code change doesn't flag. Mechanically benign reports (comment-only
edits, verified moves, 'class changed elsewhere') are auto-acked with a recorded reason and the
stamps file is re-staged. UNKNOWN never blocks.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .. import names
from . import repo_root, vault_rel_for


def snapshot_index(repo: Path) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="asbuilt-index-"))
    subprocess.run(["git", "-C", str(repo), "checkout-index", "-a", "--prefix", str(tmp) + "/"], check=True)
    # drift roots itself at the nearest .git or existing drift.lock; a snapshot has neither, and
    # without a lock at the root drift writes one next to the note. Seed an empty lock so every
    # binding made here lands at the snapshot root, where it is copied back from.
    lock = tmp / "drift.lock"
    if not lock.exists():
        lock.write_text("version = 1\n")
    return tmp


def _stamp_staged_notes(repo: Path, snap: Path, vault_rel: str, staged: list[str]) -> list[str]:
    """Stamp every staged vault note whose staged text is not what its latest stamp vouched for."""
    import shutil as _sh
    from .. import gitx, stamp as stp, stamps as st, symbols as sy
    prefix = f"{vault_rel}/"
    notes = [p[len(prefix):] for p in staged if p.startswith(prefix) and p.endswith(".md")
             and not p[len(prefix):].startswith(names.HIDDEN)]
    if not notes:
        return []
    all_stamps = st.load(snap / vault_rel)
    done: list[str] = []
    gone = 0  # deleted or renamed notes whose stamps and bindings were dropped
    idx = None  # one symbol index of the staged tree for every note stamped here
    for note in notes:
        p = snap / vault_rel / note
        if not p.exists():  # deleted, or renamed: the new name is stamped as its own note
            if all_stamps.for_note(note):
                stp.forget(snap, vault_rel, note)
                gone += 1
            continue
        latest = st.latest(st.for_note(all_stamps, note))
        if latest is not None and latest.note_hash == st.note_hash(p.read_text(encoding="utf-8")):
            continue
        try:
            idx = idx or sy.index(snap, "WORKTREE")
            stp.stamp(snap, vault_rel, note, by="pre-commit", idx=idx)
            done.append(note)
        except stp.StampError:
            continue
    if done or gone:
        for rel in ("drift.lock", st.stamps_rel(snap, vault_rel)):
            src = snap / rel
            if src.exists():
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                _sh.copy(src, repo / rel)
                gitx.run(repo, "add", rel)
    return done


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
        if not vault_rel:
            return 0
        from .. import affected as af, check as ck, gitx, stamps as st, stamp as stp
        stamps_rel = st.stamps_rel(repo, vault_rel)
        # A fix to the stamps file that isn't staged won't be in the commit: refuse rather than mislead.
        unstaged = set(gitx.changed_files(repo, cached=False))
        staged = gitx.changed_files(repo, cached=True)
        if stamps_rel in unstaged and stamps_rel not in staged:
            print(f"asbuilt: {stamps_rel} is modified but not staged; stage it (git add) or discard the change.")
            return 1
        # Fast path: no staged note and no staged file any note is bound to (site content, an asset, a new
        # file nothing mentions yet) means nothing to stamp or check, so nothing to run, drift included.
        from .. import config, drift_io
        cfg = config.load(repo)
        relevant = [p for p in staged if not config.ignored(repo, p, cfg)]
        prefix = f"{vault_rel}/"
        staged_notes = [p for p in relevant if p.startswith(prefix) and p.endswith(".md")
                        and not p[len(prefix):].startswith(names.HIDDEN)]
        bound = {t.split("#", 1)[0] for (_d, t) in drift_io.lock(repo)}
        if not staged_notes and not set(relevant) & bound:
            return 0
        try:
            drift_io.binary()
        except drift_io.DriftMissing as e:
            print(f"asbuilt: commit blocked: {e}. (Or commit with --no-verify; CI's asbuilt verify still checks.)")
            return 1
        snap = snapshot_index(repo)
        try:
            if names.folder(snap / vault_rel).name != names.folder(repo / vault_rel).name:
                print(f"asbuilt: the move from {names.OLD_FOLDER}/ to {names.FOLDER}/ is not staged; `git add -A` both, then commit again.")
                return 1
            # Notes being committed are vouched for at this commit: stamp any staged note whose text
            # differs from its last stamp (new notes included). Runs in the index snapshot so it binds
            # exactly the staged content; the resulting lock and stamps are copied back and staged.
            stamped_now = _stamp_staged_notes(repo, snap, vault_rel, staged)
            reports = af.affected(repo, vault_rel, changed=staged, snapshot=snap)
            _audit(repo, vault_rel, staged, reports)
            blocking: list[ck.Report] = []
            acked: list[str] = []
            ack_idx = None
            for r in reports:
                if r.state in (ck.FRESH, ck.UNKNOWN, ck.SNAPSHOT):
                    continue
                if ck.mechanically_benign(r):
                    kinds = ", ".join(sorted({f.kind for f in r.findings}))
                    from .. import symbols as sy
                    ack_idx = ack_idx or sy.index(repo, "WORKTREE")
                    stp.stamp(repo, vault_rel, r.note, by="pre-commit", verdict=st.ACK, reason=f"mechanical: {kinds}", idx=ack_idx)
                    acked.append(r.note)
                    continue
                blocking.append(r)
            if acked:
                gitx.run(repo, "add", stamps_rel, "drift.lock")
                print("asbuilt: auto-acked (benign to the mentioned members): " + ", ".join(acked))
            if stamped_now:
                print("asbuilt: stamped notes in this commit: " + ", ".join(stamped_now))
            if not blocking:
                return 0
            from .. import render
            print("asbuilt: commit blocked — these notes mention code this commit changes and have not been reconciled:\n")
            for r in blocking:
                print(render.render(r, max_chars=1200, show_warnings=False))
                print()
            print("Edit each note that is now wrong and `git add` it: the commit stamps it. For one that is still right:")
            for r in blocking:
                print(f"  asbuilt stamp {shlex.quote(r.note)} --ack --reason '<why>'")
            print(f"Then: git add drift.lock {shlex.quote(stamps_rel)}, and commit again.")
            return 1
        finally:
            shutil.rmtree(snap, ignore_errors=True)
    except Exception as e:
        # Fail closed at commit time too, but say so plainly.
        print(f"asbuilt: pre-commit check could not run ({type(e).__name__}: {e}). Commit blocked; use --no-verify to override.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
