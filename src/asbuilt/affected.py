"""Which notes does a code change touch? Changed files → bindings in drift.lock → notes → check."""

from __future__ import annotations

import functools
from collections.abc import Mapping
from pathlib import Path

from . import check as ck, drift_io, gitx, names, staged, stamps as st
from .workspace import RecordStore


def affected_notes(records: RecordStore, changed: list[str]) -> list[str]:
    """Notes (vault-relative) with a binding whose path is in `changed`, in drift.lock or in their stamp: a
    merge conflict settled for one side leaves a stamp whose binding the lock has lost."""
    changed_set = set(changed)
    notes: set[str] = set()
    prefix = records.ws.doc("")
    for doc, target in records.lock:
        if target.split("#", 1)[0] in changed_set and doc.startswith(prefix):
            note = doc[len(prefix):]
            if not ((s := records.stamps.latest(note)) and s.strayed(target)):
                notes.add(note)
    notes |= {n for n, s in records.all_standing() if n not in notes and changed_set & s.paths() and (records.ws.vault / n).exists()}
    return sorted(notes)


def affected(repo: str | Path, vault_rel: str, *, cached: bool = False, base: str = "HEAD") -> list[ck.Report]:
    """Reports for every note bound to a file that changed here."""
    repo = Path(repo)
    changed = gitx.changed_files(repo, cached=cached, base=base)
    with staged.complete(repo, vault_rel) as root:
        records = RecordStore.at(root, vault_rel, repo)
        return reports(records, affected_notes(records, changed), compare_edited=False)


def reports(records: RecordStore, notes: list[str], *, compare_edited: bool) -> list[ck.Report]:
    """What the check says of these notes. The gate has stamped the notes that its commit edits, so any other edited note in its copy
    was committed without a stamp, and is compared with what its last one covered (`compare_edited`)."""
    ws = records.ws
    if not notes:
        return []
    try:
        dj = drift_io.check_json(ws.files_root, git_repo=ws.git_root)
    except drift_io.DriftError as e:
        return [ck.Report(n, ck.UNKNOWN, [f"{ck.CHECKER_ERROR}: {e}"]) for n in notes]
    idx = functools.cache(lambda: ck._index(ws.files_root))
    return [ck.check(ws.files_root, ws.vault_rel, n, drift_json=dj, records=records, idx=idx, compare_edited=compare_edited) for n in notes]


class CannotVerify(RuntimeError):
    """The records to check against are not there: that must not read as a pass."""


def records_missing(lock: Mapping[tuple[str, str], str] | None, all_stamps: st.Stamps, vault_rel: str) -> str | None:
    """Why the stamps and drift.lock (None: there is no such file) can't be checked against each other."""
    if lock is None and any(s.bindings for s in all_stamps):
        return "drift.lock is missing, so nothing says which code the notes are bound to. Restore it from git"
    bound = {d for d, _ in lock or () if d.startswith(f"{vault_rel}/")}
    if bound and not all_stamps.notes():
        return (f"drift.lock binds {len(bound)} notes in {vault_rel}, but the vault's stamps.jsonl is missing or "
                "empty. Restore it from git")
    return None


def check_failed(rs: list[ck.Report]) -> str | None:
    """Why the check could not run, if it could not: such a report says nothing about its note."""
    return next((x.removeprefix(ck.CHECKER_ERROR + ": ") for r in rs for x in r.reasons if x.startswith(ck.CHECKER_ERROR)), None)


def two_folders(vault: Path, vault_rel: str) -> str | None:
    if names.leftover(vault) is None:
        return None
    return (f"{vault_rel} has stamps in both {names.OLD_FOLDER}/ and {names.FOLDER}/, because a branch from before the move was merged. "
            f"`asbuilt init --vault {vault_rel}` puts them together")


def verify(repo: str | Path, vault_rel: str, *, records: RecordStore | None = None) -> list[ck.Report]:
    """CI check: every stamped, non-snapshot note against the tree as checked out. Catches commits
    made with --no-verify, merges and rebases, which pre-commit never sees. `records`: those of the tree to look at, which
    may be a copy of what is staged."""
    if records is None and gitx.sparse(repo):  # code that isn't checked out isn't gone
        with staged.complete(Path(repo), vault_rel) as root:
            return verify(root, vault_rel, records=RecordStore.at(root, vault_rel, repo))
    records = records or RecordStore.at(repo, vault_rel)
    ws, vault = records.ws, records.ws.vault
    if not vault.is_dir():
        raise CannotVerify(f"there is no vault at {vault_rel}")
    if why := two_folders(vault, vault_rel):
        raise CannotVerify(why)
    if why := records_missing(records.lock if (ws.files_root / "drift.lock").exists() else None, records.stamps, vault_rel):
        raise CannotVerify(why)
    notes = sorted({*records.stamps.notes(), *(n for n in records.bound_notes() if (vault / n).exists())})
    if not notes:
        return []
    try:
        editing = set(gitx.changed_files(ws.git_root))  # an edit in progress: the commit that contains it stamps it
    except gitx.GitError:
        editing = set()
    try:
        dj = drift_io.check_json(ws.files_root, git_repo=ws.git_root)
    except drift_io.DriftError as e:
        return [ck.Report(n, ck.UNKNOWN, [f"{ck.CHECKER_ERROR}: {e}"]) for n in notes]
    idx = functools.cache(lambda: ck._index(ws.files_root))
    return [ck.check(ws.files_root, vault_rel, n, drift_json=dj, records=records, compare_edited=ws.doc(n) not in editing, idx=idx)
            for n in notes]


def needs_nobody(r: ck.Report) -> bool:
    """Whether nothing is known against the note, though some file it names may not be readable now."""
    return r.state == ck.FRESH or r.state == ck.UNKNOWN and all(x == "unbound" or x.startswith("parse-error") for x in r.reasons)


def unbound(repo: Path, vault_rel: str, rs: list[ck.Report]) -> dict[str, list[str]]:
    """Notes that need nobody, and name code that nothing is bound to yet: note → the mentions."""
    from . import arrivals
    fine = {r.note for r in rs if needs_nobody(r)}
    return arrivals.unbound(RecordStore.at(repo, vault_rel), functools.cache(lambda: ck._index(repo)), only=fine)


def uncovered(repo: str | Path, vault_rel: str, rs: list[ck.Report]) -> dict[str, str]:
    """Committed notes that nothing is wrong with, except that no stamp is about them as they are now: a merge put
    the text together, or it was committed past the gate. No commit is going to stamp those. Note → why."""
    editing = set(gitx.changed_files(repo))
    why = {ck.EDITED: "a merge put its text together, or it was committed past the gate", ck.WAS_DATED: st.FOUND}
    return {r.note: why[r.reasons[0]] for r in rs if r.state == ck.UNKNOWN and r.reasons and r.reasons[0] in why
            and f"{vault_rel}/{r.note}" not in editing}


def unparsed(rs: list[ck.Report]) -> str | None:
    """A line for notes that weren't checked because a file they name doesn't parse, here or in this Python:
    such a file defines nothing, so nothing in it can be compared."""
    hit = {r.note: x.removeprefix("parse-error: ") for r in rs for x in r.reasons if x.startswith("parse-error: ")}
    if not hit:
        return None
    return f"not checked, because {', '.join(sorted(set(hit.values())))} can't be parsed: {', '.join(sorted(hit))}"


def unknown(rs: list[ck.Report], notes: int = 12) -> list[str]:
    """Why nothing can be said about the notes that are `unknown`, for `verify`: each reason with its notes. Files that
    don't parse and texts without a stamp have lines of their own (`unparsed`, `uncovered`)."""
    says = {"unbound": "bound to no code, so nothing checks it",
            "note-missing": "the note is gone and its stamp is still here, which `asbuilt compact` drops",
            ck.EDITED: "edited since its stamp, and the commit that contains the edit stamps it",
            ck.WAS_DATED: "a dated record when it was stamped, and no longer one: `asbuilt ack` binds it",
            "doc-not-in-drift-output": "drift.lock has it, but drift says nothing about it",
            "anchor-not-in-drift-output": "drift.lock binds code for it that drift says nothing about"}
    by: dict[str, list[str]] = {}
    for r in rs:
        why = next((x.split(": ")[0] for x in r.reasons), "")
        if r.state == ck.UNKNOWN and why in says:
            by.setdefault(why, []).append(r.note)
    some = lambda ns: ", ".join(ns[:notes]) + (f" and {len(ns) - notes} more" if len(ns) > notes else "")
    return [f"unknown ({len(by[why])}), {text}" + (": " + some(sorted(by[why])) if why != "unbound" or len(by[why]) <= notes else
                                       " (`asbuilt coverage` lists what each note names)") for why, text in says.items() if why in by]


def _why(r: ck.Report) -> str:
    if r.reasons == [ck.EDITED]:
        return "you edited it; the commit that contains the edit stamps it"
    if r.reasons == [ck.NO_STAMP]:
        return "drift.lock binds it, but its stamp is missing"
    return "; ".join(r.reasons)


def summary_lines(reports: list[ck.Report]) -> list[str]:
    out = []
    for r in reports:
        if r.state in (ck.FRESH, ck.SNAPSHOT):
            continue
        if ck.mechanically_benign(r):
            extra = " (benign: the members it mentions are unchanged — will be auto-acked at commit)"
        else:
            kinds = sorted({"changed since its stamp" if f.kind == "unknown-base" else f.kind for f in r.findings} - {"unchanged"})
            extra = f" ({', '.join(kinds)})" if kinds else (f" ({_why(r)})" if r.reasons else "")
        out.append(f"{r.state.upper():8} {r.note}{extra}")
    return out
