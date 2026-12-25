"""`asbuilt ack`: say that notes are still right, with the reason, in one command (P45).

    asbuilt ack Gate.md "Design/CLI.md" -m "only the log format changed" Setup.md -m "renamed a local"
    asbuilt ack            # acks what can't have made a note wrong, and lists the notes that need you

Each `-m` covers the notes named since the one before. The records are staged with it, so nothing is left
to `git add`. There is no way to ack everything at once: a reason that fits every note says nothing.
"""

from __future__ import annotations

import shlex
from pathlib import Path

from . import arrivals, audit as au, checker as ck, gitx, stamp as stp, stamps as st
from .moves import CodeView
from .workspace import RecordStore, SnapshotSession, Workspace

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
    records = RecordStore(Workspace.at(repo, vault_rel))
    with records.writing():
        return _run(records, asked, by)


def _run(records: RecordStore, asked: list[tuple[list[str], str]], by: str) -> int:
    ws = records.ws
    repo, vault_rel = ws.git_root, ws.vault_rel
    if joined := records.join():
        print(f"kept the records of both branches in {' and '.join(joined)}")
    if not (repo / "drift.lock").exists() and not gitx.sparse(repo) and (why := au.records_missing(None, records.stamps, vault_rel)):
        raise AckError(f"{why}: git checkout HEAD -- drift.lock")  # an ack would make one with nothing else in it
    named = [(list(dict.fromkeys(stp.find_note(repo, vault_rel, n) for n in notes)), why) for notes, why in asked]
    not_staged = set(gitx.unstaged_files(repo)) | set(gitx.paths(repo, "ls-files", "--others", "--exclude-standard", "--", vault_rel))
    if edited := [n for notes, _ in named for n in notes if ws.doc(n) in not_staged]:
        raise AckError(f"{', '.join(edited)} {'has' if len(edited) == 1 else 'have'} an edit that isn't staged. The commit that contains an "
                       f"edit stamps it, so `git add` {'it' if len(edited) == 1 else 'them'} and there is nothing to ack")
    # An ack belongs to a commit. Code that is staged is what the commit will contain, so that is what
    # the note is checked against; with none staged, it is the files as they are here.
    said: list[str] = []
    if set(gitx.changed_files(repo, cached=True)) & records.bound_files() or gitx.sparse(repo):
        with SnapshotSession(records, seed_records_from_repo=True) as session:  # with the acks made here that nobody staged
            rc = _ack(session.records, named, by, not_staged, said)
            session.commit_records()  # with notes left that need somebody, too: what was acked is acked
    else:
        with records.or_as_they_were():  # an ack that fails leaves nothing of the ones before it, as with a session
            rc = _ack(records, named, by, not_staged, said)
        records.stage()
    for line in said:  # not before: if git can't stage the records, there is an error instead
        print(line)
    return rc


def _ack(records: RecordStore, named: list[tuple[list[str], str]], by: str, not_staged: set[str], said: list[str]) -> int:
    """`said`: takes what there is to say, which is true once the records are staged."""
    if twice := records.one_name():
        said.append(f"joined the records under another spelling of the name: {', '.join(sorted({*twice.values()}))}")
    code, index = CodeView(records.ws), au.indexed(records)
    if not named:
        return _benign(records, code, index, said)
    done: list[str] = []
    covered: list[str] = []
    unread: list[str] = []
    here: dict[str, list[str]] = {}  # file with changes that aren't staged → the notes that name it
    for notes, why in named:
        for note in notes:
            r = stp.vouch(records, note, by=by, reason=why, idx=index(), only_if_changed=True, code=code)
            (done if not r.unchanged else unread if r.unread else covered).append(note)
            for path in sorted(r.stamp.paths() & not_staged - {path for *_, path in r.unread}):
                here.setdefault(path, []).append(note)
            said += [*stp.said(r), *stp.unread_lines(r)]
    if done:
        said.append("acked and staged: " + ", ".join(done))
    if covered:
        said.append("nothing to ack, the last stamp covers this code: " + ", ".join(covered))
    if unread:
        said.append("nothing acked: " + ", ".join(unread))
    if here and records.ws.is_copy:
        said.append(f"but {', '.join(here)} {'has' if len(here) == 1 else 'have'} changes that aren't staged, and an ack covers what is staged. "
                    f"To commit them too, `git add` them and ack again: {', '.join(sorted({n for ns in here.values() for n in ns}))}")
        return 1 if covered else 0
    if here:
        said.append(f"that covers {', '.join(here)} as {'it is' if len(here) == 1 else 'they are'} here: `git add` {'it' if len(here) == 1 else 'them'} "
                    "to the same commit")
    return 0


def _benign(records: RecordStore, code: CodeView, index: au.Index, said: list[str]) -> int:
    root, repo, vault_rel = records.ws.files_root, records.ws.git_root, records.ws.vault_rel
    audit = au.audit_vault(records, include_unchecked=True, code=code, index=index)
    if audit.failed:
        raise AckError(f"nothing was checked: {audit.failed}")
    for r in audit.benign:
        stp.stamp(root, vault_rel, r.note, by="ack", verdict=st.ACK, reason=ck.mechanical_reason(r), idx=index(), records=records, code=code)
    for line in ck.let_through(audit.benign):
        said.append("acked and staged, because " + line)
    for note, why in audit.uncovered.items():
        for line in stp.said(stp.vouch(records, note, by="ack", reason=why, idx=index(), code=code)):
            said.append(line)
    if audit.uncovered:
        said.append("stamped and staged, because no stamp was about their text (a merge put it together, or it was committed past the gate): "
                    + ", ".join(audit.uncovered))
    left = audit.actionable
    settled = {n for n, kind in audit.dispositions.items() if kind.holds} | {r.note for r in audit.benign} | audit.uncovered.keys()
    late = arrivals.unbound(records, index, only=settled, code=code)  # by the stamps made here
    for note, raws in late.items():
        bound = stp.stamp(root, vault_rel, note, by="ack", verdict=st.ACK, reason=f"the code it names arrived: {', '.join(raws)}", idx=index(),
                          records=records, code=code)
        for line in stp.said(bound):
            said.append(line)
    if late:
        said.append("bound and staged, because the code these notes already named is here now. Read whether they describe it as it was built: "
                    + arrivals.line(late))
    if never := audit.unchecked:
        said.append(stp.never_stamped(never))
    if skipped := au.unparsed(audit.reports):
        said.append(skipped)
    if unmerged := gitx.paths(repo, "diff", "--name-only", "--diff-filter=U", "--", vault_rel):
        said.append(f"not looked at, because {'its' if len(unmerged) == 1 else 'their'} merge conflict isn't settled: {', '.join(unmerged)}. "
                    "Settle it, `git add`, and run this again")
    if not left:
        if not never and not unmerged and not skipped:
            said.append("every note is reconciled with the code")
        return 1 if unmerged else 0
    said.append(f"{len(left)} note{'s need' if len(left) > 1 else ' needs'} you (`asbuilt check <note>` shows what changed):")
    for line in au.summary_lines(left):
        said.append("  " + line)
    said.append(f"Edit each one that is now wrong. For those still right:\n  {command([r.note for r in left])}")
    return 1
