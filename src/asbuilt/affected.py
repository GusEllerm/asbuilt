"""Which notes does a code change touch? Changed files → bindings in drift.lock → notes → check."""

from __future__ import annotations

import functools
from pathlib import Path

from . import check as ck, drift_io, gitx, names, stamps as st


def affected_notes(repo: str | Path, vault_rel: str, changed: list[str]) -> list[str]:
    """Notes (vault-relative) with a binding whose path is in `changed`, in drift.lock or in their stamp: a
    merge conflict settled for one side leaves a stamp whose binding the lock has lost."""
    repo = Path(repo)
    changed_set = set(changed)
    notes: set[str] = set()
    prefix = f"{vault_rel}/" if vault_rel else ""
    for (doc, target), _sig in drift_io.lock(repo).items():
        if target.split("#", 1)[0] in changed_set and doc.startswith(prefix):
            notes.add(doc[len(prefix):])
    all_stamps = st.load(repo / vault_rel)
    notes |= {n for n in all_stamps.notes() if n not in notes and changed_set & all_stamps.latest(n).paths()
              and (repo / vault_rel / n).exists()}
    return sorted(notes)


def affected(repo: str | Path, vault_rel: str, *, cached: bool = False, base: str = "HEAD",
             changed: list[str] | None = None, snapshot: str | Path | None = None,
             refine: bool = False) -> list[ck.Report]:
    """Reports for every note bound to a changed file. `snapshot` runs the checks against a
    checkout-index copy (the pre-commit gate) while git operations use `repo`; the gate has stamped the
    notes this commit edits, so any other edited note there was committed without a stamp."""
    repo = Path(repo)
    if changed is None:
        changed = gitx.changed_files(repo, cached=cached, base=base)
    files_root = Path(snapshot) if snapshot else repo
    return reports(repo, vault_rel, affected_notes(files_root, vault_rel, changed), snapshot=snapshot, refine=refine)


def reports(repo: Path, vault_rel: str, notes: list[str], *, snapshot: str | Path | None = None,
            refine: bool = False) -> list[ck.Report]:
    """`affected`, for notes already picked."""
    files_root = Path(snapshot) if snapshot else repo
    if not notes:
        return []
    try:
        dj = drift_io.check_json(files_root)
    except drift_io.DriftError as e:
        return [ck.Report(n, ck.UNKNOWN, [f"{ck.CHECKER_ERROR}: {e}"]) for n in notes]
    all_stamps = st.load(files_root / vault_rel)
    idx = functools.cache(lambda: ck._index(files_root))
    return [ck.check(files_root, vault_rel, n, drift_json=dj, all_stamps=all_stamps, refine=refine, git_repo=repo, idx=idx,
                     compare_edited=snapshot is not None) for n in notes]


class CannotVerify(RuntimeError):
    """The records to check against are not there: that must not read as a pass."""


def records_missing(lock: dict | None, all_stamps: st.Stamps, vault_rel: str) -> str | None:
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


def verify(repo: str | Path, vault_rel: str, *, refine: bool = False, git_repo: str | Path | None = None) -> list[ck.Report]:
    """CI check: every stamped, non-snapshot note against the tree as checked out. Catches commits
    made with --no-verify, merges and rebases, which pre-commit never sees. `git_repo` as in `check`."""
    repo = Path(repo)
    vault = repo / vault_rel
    if not vault.is_dir():
        raise CannotVerify(f"there is no vault at {vault_rel}")
    if why := two_folders(vault, vault_rel):
        raise CannotVerify(why)
    all_stamps = st.load(vault)
    lock = drift_io.lock(repo)
    if why := records_missing(lock if (repo / "drift.lock").exists() else None, all_stamps, vault_rel):
        raise CannotVerify(why)
    prefix = f"{vault_rel}/"
    bound = {d[len(prefix):] for d, _ in lock if d.startswith(prefix)}
    notes = sorted({*all_stamps.notes(), *(n for n in bound if (vault / n).exists())})
    if not notes:
        return []
    try:
        editing = set(gitx.changed_files(git_repo or repo))  # an edit in progress: the commit that contains it stamps it
    except gitx.GitError:
        editing = set()
    try:
        dj = drift_io.check_json(repo)
    except drift_io.DriftError as e:
        return [ck.Report(n, ck.UNKNOWN, [f"{ck.CHECKER_ERROR}: {e}"]) for n in notes]
    idx = functools.cache(lambda: ck._index(repo))
    return [ck.check(repo, vault_rel, n, drift_json=dj, all_stamps=all_stamps, refine=refine,
                     compare_edited=f"{vault_rel}/{n}" not in editing, git_repo=git_repo, idx=idx) for n in notes]


def unbound(repo: Path, vault_rel: str, rs: list[ck.Report]) -> dict[str, list[str]]:
    """Notes that need nobody, and name code that nothing is bound to yet: note → the mentions."""
    from . import arrivals
    fine = {r.note for r in rs if r.state == ck.FRESH or r.reasons == ["unbound"]}
    return arrivals.unbound(repo, vault_rel, st.load(repo / vault_rel), functools.cache(lambda: ck._index(repo)), only=fine)


def unparsed(rs: list[ck.Report]) -> str | None:
    """A line for notes that weren't checked because a file they name doesn't parse, here or in this Python:
    such a file defines nothing, so nothing in it can be compared."""
    hit = {r.note: x.removeprefix("parse-error: ") for r in rs for x in r.reasons if x.startswith("parse-error: ")}
    if not hit:
        return None
    return f"not checked, because {', '.join(sorted(set(hit.values())))} can't be parsed: {', '.join(sorted(hit))}"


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
