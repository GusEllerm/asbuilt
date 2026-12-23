"""`asbuilt ack`: say that notes are still right, with the reason, in one command (P45).

    asbuilt ack Gate.md "Design/CLI.md" -m "only the log format changed" Setup.md -m "renamed a local"
    asbuilt ack            # acks what can't have made a note wrong, and lists the notes that need you

Each `-m` covers the notes named since the one before. The records are staged with it, so nothing is left
to `git add`. There is no way to ack everything at once: a reason that fits every note says nothing.
"""

from __future__ import annotations

import shlex
from pathlib import Path

from . import affected as af, check as ck, drift_io, gitx, staged, stamp as stp, stamps as st, symbols as sy

WHY = "<why>"


class AckError(RuntimeError):
    pass


def argv(args: list[str]) -> list[str]:
    """argparse can't keep notes and options in the order they were given, so each note becomes an option too."""
    out, it = [], iter(args)
    for a in it:
        if a == "--":
            out += [f"--note={x}" for x in it]
        elif a in ("-m", "--reason", "--repo", "--vault", "--by"):
            out += [a, *([v] if (v := next(it, None)) is not None else [])]
        else:
            out.append(a if a.startswith("-") else f"--note={a}")
    return out


def groups(steps: list[tuple[str, str]]) -> list[tuple[list[str], str]]:
    """[("note", a), ("why", x), …] as [([a], x), …]."""
    out, now = [], []
    for kind, value in steps:
        if kind == "note":
            now.append(value)
            continue
        if not now:
            raise AckError("-m says why the notes before it are still right, so name them first (`asbuilt ack` lists them)")
        if value.strip() in ("", WHY):
            raise AckError("say why: the reason is what the next reader of the note's history gets")
        out.append((now, value.strip()))
        now = []
    if now:
        raise AckError(f"say why {', '.join(now)} {'is' if len(now) == 1 else 'are'} still right: -m \"…\"")
    return out


def command(notes: list[str]) -> str:
    return f"asbuilt ack {' '.join(shlex.quote(n) for n in notes)} -m \"{WHY}\""


def run(repo: Path, vault_rel: str, asked: list[tuple[list[str], str]], *, by: str = "human") -> int:
    repo = Path(repo)
    named = [([stp.find_note(repo, vault_rel, n) for n in notes], why) for notes, why in asked]
    with st.writing(repo / vault_rel):
        # An ack belongs to a commit. Code that is staged is what the commit will contain, so that is what
        # the note is checked against; with none staged, it is the files as they are here.
        bound = {t.split("#", 1)[0] for _, t in drift_io.lock(repo)}
        if set(gitx.changed_files(repo, cached=True)) & bound:
            with staged.tree(repo, vault_rel) as root:
                staged.copy_records(repo, root, vault_rel)  # acks made here that nobody staged
                rc = _ack(root, repo, vault_rel, named, by)
                staged.copy_records(root, repo, vault_rel)
        else:
            rc = _ack(repo, repo, vault_rel, named, by)
        staged.stage_records(repo, vault_rel)
    return rc


def _ack(root: Path, repo: Path, vault_rel: str, named: list[tuple[list[str], str]], by: str) -> int:
    idx = sy.index(root, "WORKTREE")
    if not named:
        return _benign(root, repo, vault_rel, idx)
    done, covered = [], []
    for notes, why in named:
        for note in notes:
            r = _one(root, vault_rel, note, by, why, idx)
            (covered if r.unchanged else done).append(note)
            for line in stp.ambiguous_lines(note, r.news):
                print(line)
    if done:
        print("acked and staged: " + ", ".join(done))
    if covered:
        print("nothing to ack, the last stamp covers this code: " + ", ".join(covered))
    return 0


def _one(root: Path, vault_rel: str, note: str, by: str, why: str, idx) -> stp.StampResult:
    """An ack, or the first stamp of this text: whoever says a note is right shouldn't have to know which."""
    text_hash = st.note_hash((root / vault_rel / note).read_text(encoding="utf-8"))
    known = any(s.note_hash == text_hash for s in st.load(root / vault_rel).for_note(note))
    return stp.stamp(root, vault_rel, note, by=by, verdict=st.ACK if known else None, reason=why, idx=idx, only_if_changed=True)


def _benign(root: Path, repo: Path, vault_rel: str, idx) -> int:
    reports = af.verify(root, vault_rel, git_repo=repo)
    if failed := af.check_failed(reports):
        raise AckError(f"nothing was checked: {failed}")
    benign = [r for r in reports if ck.mechanically_benign(r)]
    for r in benign:
        stp.stamp(root, vault_rel, r.note, by="ack", verdict=st.ACK, reason=ck.mechanical_reason(r), idx=idx)
    if benign:
        print("acked and staged, because nothing they say changed: " + ", ".join(r.note for r in benign))
    left = [r for r in reports if r.state in (ck.CHANGED, ck.BROKEN) and r not in benign]
    if not left:
        print("every note is reconciled with the code")
        return 0
    print(f"{len(left)} note{'s need' if len(left) > 1 else ' needs'} you (`asbuilt check <note>` shows what changed):")
    for line in af.summary_lines(left):
        print("  " + line)
    print(f"Edit each one that is now wrong. For those still right:\n  {command([r.note for r in left])}")
    return 1
