"""`asbuilt ack`: say that notes are still right, with the reason, in one command (P45).

    asbuilt ack Gate.md "Design/CLI.md" -m "only the log format changed" Setup.md -m "renamed a local"
    asbuilt ack            # acks what can't have made a note wrong, and lists the notes that need you

Each `-m` covers the notes named since the one before. The records are staged with it, so nothing is left
to `git add`. There is no way to ack everything at once: a reason that fits every note says nothing.
"""

from __future__ import annotations

import shlex
from pathlib import Path

from . import affected as af, arrivals, check as ck, drift_io, gitx, staged, stamp as stp, stamps as st, symbols as sy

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
    if joined := staged.join(repo, vault_rel):
        print(f"kept the records of both branches in {' and '.join(joined)}")
    named = [([stp.find_note(repo, vault_rel, n) for n in notes], why) for notes, why in asked]
    prefix = f"{vault_rel}/"
    not_staged = set(gitx.unstaged_files(repo)) | set(gitx.paths(repo, "ls-files", "--others", "--exclude-standard", "--", vault_rel))
    if edited := [n for notes, _ in named for n in notes if prefix + n in not_staged]:
        raise AckError(f"{', '.join(edited)} {'has' if len(edited) == 1 else 'have'} an edit that isn't staged. The commit that contains an "
                       f"edit stamps it, so `git add` {'it' if len(edited) == 1 else 'them'} and there is nothing to ack")
    with st.writing(repo / vault_rel):
        # An ack belongs to a commit. Code that is staged is what the commit will contain, so that is what
        # the note is checked against; with none staged, it is the files as they are here.
        bound = af.bound_files(repo, vault_rel, st.load(repo / vault_rel), drift_io.lock(repo))
        if set(gitx.changed_files(repo, cached=True)) & bound or gitx.sparse(repo):
            with staged.tree(repo, vault_rel) as root:
                staged.copy_records(repo, root, vault_rel)  # acks made here that nobody staged
                rc = _ack(root, repo, vault_rel, named, by, not_staged)
                staged.copy_records(root, repo, vault_rel)
        else:
            rc = _ack(repo, repo, vault_rel, named, by, not_staged)
        staged.stage_records(repo, vault_rel)
    return rc


def _ack(root: Path, repo: Path, vault_rel: str, named: list[tuple[list[str], str]], by: str, not_staged: set[str]) -> int:
    idx = sy.index(root, "WORKTREE")
    if not named:
        return _benign(root, repo, vault_rel, idx)
    done: list[str] = []
    covered: list[str] = []
    here: dict[str, list[str]] = {}  # file with changes that aren't staged → the notes that name it
    for notes, why in named:
        for note in notes:
            r = stp.vouch(root, vault_rel, note, by=by, reason=why, idx=idx, only_if_changed=True, git_repo=repo)
            (covered if r.unchanged else done).append(note)
            for path in sorted(r.stamp.paths() & not_staged):
                here.setdefault(path, []).append(note)
            for line in stp.said(r):
                print(line)
    if done:
        print("acked and staged: " + ", ".join(done))
    if covered:
        print("nothing to ack, the last stamp covers this code: " + ", ".join(covered))
    if here and root != repo:
        print(f"but {', '.join(here)} {'has' if len(here) == 1 else 'have'} changes that aren't staged, and an ack covers what is staged. "
              f"To commit them too, `git add` them and ack again: {', '.join(sorted({n for ns in here.values() for n in ns}))}")
        return 1 if covered else 0
    if here:
        print(f"that covers {', '.join(here)} as {'it is' if len(here) == 1 else 'they are'} here: `git add` {'it' if len(here) == 1 else 'them'} "
              "to the same commit")
    return 0


def _benign(root: Path, repo: Path, vault_rel: str, idx) -> int:
    reports = af.verify(root, vault_rel, git_repo=repo)
    if failed := af.check_failed(reports):
        raise AckError(f"nothing was checked: {failed}")
    benign = [r for r in reports if ck.mechanically_benign(r)]
    for r in benign:
        stp.stamp(root, vault_rel, r.note, by="ack", verdict=st.ACK, reason=ck.mechanical_reason(r), idx=idx, git_repo=repo)
    for line in ck.let_through(benign):
        print("acked and staged, because " + line)
    left = [r for r in reports if r.state in (ck.CHANGED, ck.BROKEN) and r not in benign]
    unstamped = af.uncovered(repo, vault_rel, reports)
    for note, why in unstamped.items():
        for line in stp.said(stp.vouch(root, vault_rel, note, by="ack", reason=why, idx=idx, git_repo=repo)):
            print(line)
    if unstamped:
        print("stamped and staged, because no stamp was about their text (a merge put it together, or it was committed past the gate): "
              + ", ".join(unstamped))
    late = arrivals.unbound(root, vault_rel, st.load(root / vault_rel), lambda: idx, only={r.note for r in reports} - {r.note for r in left})
    for note, raws in late.items():
        bound = stp.stamp(root, vault_rel, note, by="ack", verdict=st.ACK, reason=f"the code it names arrived: {', '.join(raws)}", idx=idx,
                          git_repo=repo)
        for line in stp.said(bound):
            print(line)
    if late:
        print("bound and staged, because the code these notes already named is here now. Read whether they describe it as it was built: "
              + arrivals.line(late))
    if never := stp.unchecked(repo, vault_rel):
        print(stp.never_stamped(never))
    if unmerged := gitx.paths(repo, "diff", "--name-only", "--diff-filter=U", "--", vault_rel):
        print(f"not looked at, because {'its' if len(unmerged) == 1 else 'their'} merge conflict isn't settled: {', '.join(unmerged)}. "
              "Settle it, `git add`, and run this again")
    if not left:
        if not never and not unmerged:
            print("every note is reconciled with the code")
        return 1 if unmerged else 0
    print(f"{len(left)} note{'s need' if len(left) > 1 else ' needs'} you (`asbuilt check <note>` shows what changed):")
    for line in af.summary_lines(left):
        print("  " + line)
    print(f"Edit each one that is now wrong. For those still right:\n  {command([r.note for r in left])}")
    return 1
