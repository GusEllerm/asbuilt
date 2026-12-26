"""What the check says of many notes at once: those that a change of the code touches (`affected`), and the whole vault
(`audit_vault`), which `verify`, `ack` and `rebind` go by.

Only `rebind`, at the end, writes anything: it stamps again what the audit finds nothing against.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from . import arrivals, checker as ck, drift_io, gitx, staged, stamp as stp, stamps as st, symbols as sy, vault as vt
from .checker import Report, ReportDisposition as Is
from .moves import CodeView
from .workspace import RecordStore, Workspace

Index = Callable[[], sy.SymbolIndex]  # makes the index when it is first asked for: a run where no note needs it is a second faster


def indexed(records: RecordStore) -> Index:
    """The index of the records' tree, made once."""
    return functools.cache(lambda: sy.index_worktree(records.ws.files_root))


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


def affected(repo: str | Path, vault_rel: str, *, cached: bool = False, base: str = "HEAD") -> list[Report]:
    """Reports for every note bound to a file that changed here."""
    repo = Path(repo)
    changed = gitx.changed_files(repo, cached=cached, base=base)
    with staged.complete(repo, vault_rel) as root:
        records = RecordStore.at(root, vault_rel, repo)
        return reports(records, affected_notes(records, changed), compare_edited=False)


def reports(records: RecordStore, notes: list[str], *, compare_edited: bool, code: CodeView | None = None,
            index: Index | None = None) -> list[Report]:
    """What the check says of these notes. The gate has stamped the notes that its commit edits, so any other edited note in its copy
    was committed without a stamp, and is compared with what its last one covered (`compare_edited`)."""
    return _reports(records, notes, set() if compare_edited else set(notes), code or CodeView(records.ws), index or indexed(records))


def _reports(records: RecordStore, notes: list[str], editing: set[str], code: CodeView, index: Index) -> list[Report]:
    """`editing`: those with an edit that a commit is still going to stamp, so that there is nothing to compare it with."""
    ws = records.ws
    if not notes:
        return []
    try:
        dj = drift_io.check_json(ws.files_root, git_repo=ws.git_root)
    except drift_io.DriftError as e:
        return [Report(n, ck.UNKNOWN, [f"{ck.CHECKER_ERROR}: {e}"]) for n in notes]
    late = f"{ck.CHECKER_ERROR}: no time left to check it"  # without drift the check of a note says less than it seems to
    return [ck.check(ws.files_root, ws.vault_rel, n, drift_json=dj, records=records, idx=index, compare_edited=n not in editing, code=code)
            if not drift_io.expired() else Report(n, ck.UNKNOWN, [late]) for n in notes]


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


def check_failed(rs: list[Report]) -> str | None:
    """Why the check could not run, if it could not: such a report says nothing about its note."""
    return next((x.removeprefix(ck.CHECKER_ERROR + ": ") for r in rs for x in r.reasons if x.startswith(ck.CHECKER_ERROR)), None)


class MergedPR(NamedTuple):
    """A pull request that a note calls open, and the commit that says it was merged."""
    note: str
    line: int
    number: int
    commit: str
    date: str
    subject: str
    snippet: str  # what the note says


@dataclass(frozen=True)
class VaultAudit:
    """What the check says of every note with a stamp or a binding, and what that asks for (`ReportDisposition`)."""

    reports: list[Report]
    dispositions: dict[str, Is]  # by note
    # What takes more than the check, for whoever asks for it (`audit_vault`).
    arrivals: dict[str, list[str]] = field(default_factory=dict)  # notes that name code nothing is bound to yet → the mentions
    unchecked: list[str] = field(default_factory=list)  # committed notes that name something, and have no stamp and no report
    ack_counts: dict[str, int] = field(default_factory=dict)  # how often somebody acked the note's text as it is now, if ever
    merged_prs: list[MergedPR] = field(default_factory=list)  # that a note still calls open, with a stamp or without. No reason to fail

    def those(self, *kinds: Is) -> list[Report]:
        return [r for r in self.reports if self.dispositions[r.note] in kinds]

    @property
    def failed(self) -> str | None:
        """Why the check could not run, if it could not. Then nothing else here says anything."""
        return check_failed(self.reports)

    @property
    def benign(self) -> list[Report]:
        return self.those(Is.BENIGN)

    @property
    def actionable(self) -> list[Report]:
        return self.those(Is.ACTIONABLE)

    @property
    def uncovered(self) -> dict[str, str]:
        """Committed notes that nothing is wrong with, except that no stamp is about them as they are now: a merge put
        the text together, or it was committed past the gate. No commit is going to stamp those. Note → why."""
        why = {ck.EDITED: "a merge put its text together, or it was committed past the gate", ck.WAS_DATED: st.FOUND}
        return {r.note: why[ck.WAS_DATED if ck.WAS_DATED in r.reasons else ck.EDITED] for r in self.those(Is.UNCOVERED)}


def audit_vault(records: RecordStore, *, include_arrivals: bool = False, include_unchecked: bool = False, include_ack_counts: bool = False,
                include_prs: bool = False, code: CodeView | None = None, index: Index | None = None) -> VaultAudit:
    """Every stamped note against the code as it is checked out, or as it is in the copy that the records are of. Catches commits
    made with --no-verify, merges and rebases, which pre-commit never sees. Writes nothing. `code`, `index`: from whoever stamps
    notes of the same tree afterwards."""
    ws = records.ws
    if not ws.is_copy and gitx.sparse(ws.git_root):  # code that isn't checked out isn't gone
        with staged.complete(ws.git_root, ws.vault_rel) as root:
            return audit_vault(RecordStore.at(root, ws.vault_rel, ws.git_root), include_arrivals=include_arrivals,
                               include_unchecked=include_unchecked, include_ack_counts=include_ack_counts, include_prs=include_prs)
    if not ws.vault.is_dir():
        raise CannotVerify(f"there is no vault at {ws.vault_rel}")
    if why := records_missing(records.lock if (ws.files_root / "drift.lock").exists() else None, records.stamps, ws.vault_rel):
        raise CannotVerify(why)
    code, index = code or CodeView(ws), index or indexed(records)
    notes = sorted({*records.stamps.notes(), *(n for n in records.bound_notes() if (ws.vault / n).exists())})
    try:
        changed = set(gitx.changed_files(ws.git_root)) if notes else set()
    except gitx.GitError:
        changed = set()
    editing = {n for n in notes if ws.doc(n) in changed}  # the commit that contains the edit stamps it
    rs = _reports(records, notes, editing, code, index)
    kinds = {r.note: ck.classify_report(r, editing=r.note in editing) for r in rs}
    if check_failed(rs):
        return VaultAudit(rs, kinds)
    return VaultAudit(rs, kinds,
                      arrivals.unbound(records, index, only={n for n, kind in kinds.items() if kind.holds}, code=code) if include_arrivals else {},
                      stp.unchecked(ws.git_root, ws.vault_rel, records) if include_unchecked else [],
                      _ack_counts(records, [n for n, kind in kinds.items() if kind is not Is.SNAPSHOT]) if include_ack_counts else {},
                      _merged_prs(ws) if include_prs else [])


def _ack_counts(records: RecordStore, notes: list[str]) -> dict[str, int]:
    vault = records.ws.vault
    counts = {n: st.acked(records.stamps.for_note(n), st.note_hash(st.read_note(vault, n))) for n in notes if (vault / n).is_file()}
    return {n: times for n, times in counts.items() if times}


_MERGE = re.compile(r"merge (?:pull request|PR) #(\d{1,9})\b", re.I)
_SQUASH = re.compile(r"(?:\s*\(#\d{1,9}\))+\s*$")  # at the end: `Revert "a gauge (#51)"` is no merge


def _merged_prs(ws: Workspace) -> list[MergedPR]:
    """The pull requests that a living note calls open and that HEAD has, by what GitHub writes into the commit. Git is asked only if a
    note calls one open."""
    said = [(n.rel, pr) for n in vt.Vault.load(ws.vault, ws.config.memory).notes.values() for pr in vt.open_prs(n.text)
            if not ws.is_snapshot(n.rel, n.text)]
    if not said or not gitx.has_head(ws.git_root):
        return []
    url = gitx.run(ws.git_root, "remote", "get-url", "origin", check=False).strip()
    here = re.split(r"[/:\\]", url.rstrip("/").removesuffix("/.git"))[-1].removesuffix(".git") if url else ws.git_root.resolve().name
    said = [(note, pr) for note, pr in said if pr.repo_hint is None or pr.repo_hint.lower() == here.lower()]
    squashed: dict[int, tuple[str, str, str]] = {}
    merged: dict[int, tuple[str, str, str]] = {}
    for commit in gitx.subjects(ws.git_root) if said else []:  # the oldest of several counts: what came later only speaks of it
        if m := _MERGE.match(commit[2]):
            merged[int(m[1])] = commit
        if m := _SQUASH.search(commit[2]):
            squashed |= dict.fromkeys(map(int, re.findall(r"\d+", m[0])), commit)
    landed = squashed | merged
    return sorted(MergedPR(note, pr.line, pr.number, *landed[pr.number], pr.snippet) for note, pr in said if pr.number in landed)


def verify(repo: str | Path, vault_rel: str, *, records: RecordStore | None = None) -> list[Report]:
    """The reports of `audit_vault`, for whoever needs no more. `records`: those of the tree to look at, which may be a copy of what is
    staged."""
    return audit_vault(records or RecordStore.at(repo, vault_rel)).reports


def unparsed(rs: list[Report]) -> str | None:
    """A line for notes that weren't checked because a file they name doesn't parse, here or in this Python:
    such a file defines nothing, so nothing in it can be compared."""
    hit = {r.note: files for r in rs if (files := ck.unparsed_files(r))}
    if not hit:
        return None
    return f"not checked, because {', '.join(sorted({f for files in hit.values() for f in files}))} can't be parsed: {', '.join(sorted(hit))}"


def unknown(rs: list[Report], notes: int = 12) -> list[str]:
    """Why nothing can be said about the notes that are `unknown`, for `verify`: each reason with its notes. Files that
    don't parse and texts without a stamp have lines of their own (`unparsed`, `uncovered`)."""
    says = {ck.UNBOUND: "bound to no code, so nothing checks it",
            "note-missing": "the note is gone and its stamp is still here, which `asbuilt compact` drops",
            ck.EDITED: "edited since its stamp, and the commit that contains the edit stamps it",
            ck.WAS_DATED: "a dated record when it was stamped, and no longer one: `asbuilt ack` binds it",
            "doc-not-in-drift-output": "drift.lock has it, but drift says nothing about it",
            "anchor-not-in-drift-output": "drift.lock binds code for it that drift says nothing about"}
    by: dict[str, list[str]] = {}
    for r in rs:
        if r.state != ck.UNKNOWN and ck.classify_report(r) is not Is.UNKNOWN:
            continue
        whys = [x.split(": ")[0] for x in r.reasons]
        # That a note was edited is the reason only if there is no other.
        if why := next((x for x in whys if x in says and (x != ck.EDITED or whys == [ck.EDITED])), None):
            by.setdefault(why, []).append(r.note)

    def some(ns: list[str]) -> str:
        return ", ".join(ns[:notes]) + (f" and {len(ns) - notes} more" if len(ns) > notes else "")

    return [f"unknown ({len(by[why])}), {text}" + (": " + some(sorted(by[why])) if why != ck.UNBOUND or len(by[why]) <= notes else
                                       " (`asbuilt coverage` lists what each note names)") for why, text in says.items() if why in by]


def _why(r: Report) -> str:
    if r.reasons == [ck.EDITED]:
        return "you edited it; the commit that contains the edit stamps it"
    if r.reasons == [ck.NO_STAMP]:
        return "drift.lock binds it, but its stamp is missing"
    return "; ".join(r.reasons)


def summary_lines(rs: list[Report]) -> list[str]:
    out = []
    for r in rs:
        if r.state in (ck.FRESH, ck.SNAPSHOT):
            continue
        if (kind := ck.classify_report(r)) is Is.BENIGN:
            extra = " (benign: the members it mentions are unchanged — will be auto-acked at commit)"
        else:
            # Where nobody has to look, the reason is what wasn't compared, and not the harmless change beside it.
            found = r.findings if kind is Is.ACTIONABLE else []
            kinds = sorted({"changed since its stamp" if f.kind == "unknown-base" else f.kind for f in found} - {"unchanged"})
            extra = f" ({', '.join(kinds)})" if kinds else (f" ({_why(r)})" if r.reasons else "")
        out.append(f"{r.state.upper():8} {r.note}{extra}")
    return out


class Rebound(NamedTuple):
    done: list[str]
    edited: list[str]  # since their stamp: left for the commit that contains the edit
    changed: list[str]  # code they name changed and nobody has looked: left for a person
    unchanged: int  # already bind what they would bind
    ambiguous: dict[str, int]  # note → names that several files define, so that nothing checks
    turned: list[str]  # what a mention means now, where that is other code than before
    left: dict[str, int]  # note → words that are names of code written after it, so they stay unbound
    lost: dict[str, list[str]]  # what nothing checks any more: why → the mentions, note by note
    failed: list[str]  # what drift could not bind
    joined: list[str]  # had records under another spelling of the name


def rebind(repo: str | Path, vault_rel: str, *, reason: str, by: str = "human") -> Rebound:
    """Re-stamp every note whose text is what its latest stamp vouched for, under the current binding
    rules (an ack: the note is unchanged, only what it binds is). For upgrades that change resolution,
    e.g. 0.2's TypeScript symbols replacing whole-file anchors. A new stamp vouches for the code as it is
    now, so a note whose code changed since its stamp is not touched: until 0.2.3 an upgrade marked those
    as verified. A note that already binds what it would bind gets no new stamp (1,027 of one adopter's
    1,043 rebind stamps said nothing new)."""
    records = RecordStore.at(repo, vault_rel)
    stp.whole(repo)
    with records.writing():  # what the check says of a note has to hold until the note is stamped
        return _rebind(records, reason, by)


def _rebind(records: RecordStore, reason: str, by: str) -> Rebound:
    ws = records.ws
    names = records.one_name()
    code, index = CodeView(ws), indexed(records)
    audit = audit_vault(records, code=code, index=index)
    if audit.failed:
        raise stp.StampError("drift could not check the notes, so nothing says which of them are up to date")
    cant_read = {r.note for r in audit.reports if ck.unparsed_files(r)}
    out = Rebound([], [], [], 0, {}, [], {}, {}, [], sorted({*names.values()}))
    committed = {(names.get(note, note), *rest) for note, *rest in st.committed(ws.files_root, ws.vault_rel)}
    for note in records.stamps.notes():
        p = ws.vault / note
        if not p.exists():
            continue
        text_hash = st.note_hash(st.read_note(ws.vault, note))
        latest = records.previous(note, text_hash, code)
        if latest is None or latest.snapshot:
            continue
        if note in cant_read:
            out.changed.append(note)  # a file that doesn't parse defines nothing, so its bindings would go
            continue
        if latest.note_hash != text_hash:
            out.edited.append(note)
            continue
        if audit.dispositions[note] in (Is.ACTIONABLE, Is.UNKNOWN):  # or drift leaves out code of it, so nothing says whether that changed
            out.changed.append(note)
            continue
        # An ack that isn't committed yet has its reason only in the stamp that this one takes the place of.
        mine = latest.reason and (note, latest.stamped, latest.by, latest.reason) not in committed
        r = stp.stamp(ws.files_root, ws.vault_rel, note, by=latest.by if mine else by, verdict=st.ACK, reason=latest.reason if mine else reason,
                      idx=index(), only_if_changed=True, rules=True, records=records, code=code)
        if r.ambiguous:
            out.ambiguous[note] = len({x.mention.raw for x in r.ambiguous})
        if r.left:
            out.left[note] = len(r.left)
        if r.unchanged:
            out = out._replace(unchanged=out.unchanged + 1)
        else:
            out.done.append(note)
            out.turned.extend(f"{note}: `{raw}` (line {line}): {now}, was {was}" for raw, line, was, now in r.turned)
            out.failed.extend(f"{note}: {f}" for f in r.failed)
            for why, those in r.dropped().items():
                out.lost.setdefault(why, []).append(f"{note}: {those}")
    return out
