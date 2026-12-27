"""The freshness check of one note: state machine (design §6.5) plus findings with was/now. And what a report comes to
(`classify_report`), which every command goes by.

Never writes anything.
"""

from __future__ import annotations

import functools
import itertools
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any

from . import astdiff, config, drift_io, gitx, langs, mentions as mn, stamps as st, symbols as sy, workflows
from .moves import CodeView, moves, stamped_source
from .planner import is_path_of, names_in, plan, rewritten
from .workspace import RecordStore, Workspace

FRESH, CHANGED, BROKEN, UNKNOWN, SNAPSHOT = "fresh", "changed", "broken", "unknown", "snapshot"
EDITED = "edited-since-stamp"  # UNKNOWN: the note's text is not what its stamp vouched for
CHECKER_ERROR = "checker-error"  # UNKNOWN: drift is missing or failed, so nothing was checked
NO_STAMP = "stamp-missing"  # CHANGED: drift.lock binds the note, but nothing says what it was checked against
WAS_DATED = "it was a dated record when it was stamped, and no longer is"  # UNKNOWN: so it binds nothing
UNBOUND = "unbound"  # UNKNOWN: it names no code that is here
PARSE_ERROR = "parse-error"  # UNKNOWN, with the file: what is in there can't be compared


@dataclass
class Finding:
    target: str  # drift target, path#Top or path
    path: str
    qualname: str  # what the note mentioned (may be Top.method)
    kind: str  # astdiff kind, or "anchor-missing"
    was: str | None
    now: str | None
    note_lines: list[int]
    base_commit: str | None
    detail: str = ""


@dataclass
class Report:
    note: str
    state: str
    reasons: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    stamp: st.Stamp | None = None
    warnings: list[str] = field(default_factory=list)  # state-independent: dangling mentions etc.

    def to_dict(self) -> dict[str, Any]:
        return {
            "note": self.note, "state": self.state, "reasons": self.reasons,
            "findings": [f.__dict__ for f in self.findings],
            "stamped": self.stamp.stamped if self.stamp else None,
            "warnings": self.warnings,
        }


def _note_lines(text: str, raws: list[list[Any]]) -> list[int]:
    """Re-locate mentions in the current note text (line numbers may have moved)."""
    lines = text.splitlines()
    out: set[int] = set()
    for raw, old_line in raws:
        needle = f"`{raw}`"
        if 0 < old_line <= len(lines) and needle in lines[old_line - 1]:
            out.add(old_line)
            continue
        for i, l in enumerate(lines, 1):
            if needle in l:
                out.add(i)
    return sorted(out)


def check(repo: str | Path, vault_rel: str, note: str, *, drift_json: dict[str, Any] | None = None, text: str | None = None,
          idx: sy.SymbolIndex | Callable[[], sy.SymbolIndex] | None = None, git_repo: str | Path | None = None, compare_edited: bool = False,
          records: RecordStore | None = None, code: CodeView | None = None) -> Report:
    """A flag stands also when none of the mentioned members changed, and the findings then say that the change is
    elsewhere in the class (D13): without those there were 40% fewer flags, and 25% fewer real catches.
    `text` overrides the note's on-disk content, to ask whether an earlier text is wrong about this code.
    `idx`: the tree's symbol index, or a function that makes it, called only for notes that need it.
    `git_repo` points at the repository for git operations when `repo` is a snapshot without .git
    (the pre-commit index snapshot).
    `records`, `code`: those of this tree, from whoever checks more than one note; they say what `git_repo` is, too.
    `compare_edited=True` compares a note edited since its stamp with what the stamp covered. For edits
    that are already committed (a merge that combined two, a commit with --no-verify): no commit is going
    to stamp those, and as plain `unknown` they let every later change to their code pass."""
    records = records or RecordStore.at(repo, vault_rel, git_repo)
    ws, cfg = records.ws, records.ws.config
    code = code or CodeView(ws)
    repo, git_repo, doc = ws.files_root, ws.git_root, ws.doc(note)
    note_path = ws.vault / note
    if text is None:
        if not note_path.exists():
            return Report(note, UNKNOWN, ["note-missing"])
        text = st.read_note(ws.vault, note)
    current = st.note_hash(text)

    note_stamps = records.stamps.for_note(note)
    latest = st.latest(note_stamps)
    if ws.is_snapshot(note, text):
        return Report(note, SNAPSHOT, ["dated record; not checked against code"], stamp=latest)
    lock = records.lock
    if not note_stamps:
        if any(d == doc for d, _ in lock):  # a merge conflict settled for one side drops the other's stamps
            return Report(note, CHANGED, [NO_STAMP])
        return Report(note, UNKNOWN, ["never-stamped"])
    edited = not any(s.note_hash == current for s in note_stamps)
    if edited and not compare_edited:
        return Report(note, UNKNOWN, [EDITED], stamp=latest)
    stamp, odd = st.vouched(note_stamps, current, lock, doc, code)
    if stamp.snapshot:
        return Report(note, UNKNOWN, [WAS_DATED], stamp=stamp)
    given = idx
    index = given if callable(given) else functools.cache(lambda: given or sy.index_worktree(repo))
    if edited and (alone := {t for d, t in lock if d == doc} - {t for s in note_stamps for t in s.bindings}):
        # A conflict in stamps.jsonl settled for one side: what the other bound is only in the lock.
        if alone & plan(ws, note, text, index(), stamp, code=code).quals.keys():
            return Report(note, CHANGED, [NO_STAMP], stamp=stamp)
    arrived = _arrived(doc, text, stamp, index)
    if not stamp.bindings:
        if arrived:
            return Report(note, CHANGED, [EDITED] if edited else [], arrived, stamp)
        return Report(note, UNKNOWN, [EDITED if edited else UNBOUND], stamp=latest if edited else stamp)

    try:
        dj = drift_json if drift_json is not None else drift_io.check_json(repo, git_repo=git_repo)
    except drift_io.DriftError as e:
        return Report(note, UNKNOWN, [f"{CHECKER_ERROR}: {e}"], stamp=stamp)
    anchors = drift_io.anchors_for(dj, doc)
    if anchors is None and any(d == doc for d, _ in lock):
        return Report(note, UNKNOWN, ["doc-not-in-drift-output"], stamp=stamp)
    by_target = {a["identity"]: a for a in anchors or ()}

    state = CHANGED if arrived else FRESH
    reasons: list[str] = []
    findings: list[Finding] = arrived
    known = {*stamp.unresolved, *stamp.ambiguous, *(raw for raws in stamp.mentions.values() for raw, _line in raws)}
    added = [m for m in mn.mentions(text) if m.raw not in known] if edited else []
    for target, binding in stamp.bindings.items():
        a = by_target.get(target)
        path = target.split("#", 1)[0]
        if ws.ignored(path):
            continue  # declared out of scope after this stamp was made: takes effect without re-stamping
        raws = stamp.mentions.get(target, [])
        if stamp.strayed(target):
            continue
        again = [m for m in added if rewritten(m, binding, raws, path)]
        lines = _note_lines(text, raws) or sorted({m.line for m in again})
        if not lines and (edited or raws):
            continue  # an edit removed the mention
        if edited:
            binding = _still_named(binding, raws, text, again)
        if a is None and (doc, target) in lock:
            state = _worse(state, UNKNOWN)
            reasons.append(f"anchor-not-in-drift-output: {target}")
            continue
        if a is None or target in odd:  # drift.lock lost the binding, or has another: compare with the stamp's
            a = _look(ws, target, binding.sig)
        says = (a.get("reason") or {}).get("code")
        # Only code and config files are read as text: a note may bind an image, which has no text.
        current_text = (repo / path).read_text(encoding="utf-8", errors="replace") \
            if (lang := langs.backend_for(path)) and (repo / path).is_file() else None
        # drift reports a TS symbol missing when it can no longer parse the file (JSX added to a .js
        # file); if asbuilt still finds it there, it is a change to compare, not a broken anchor. If asbuilt
        # can't parse it either, nothing says that the symbol is gone.
        lost_by_drift = (says == "symbol_not_found" and "#" in target and langs.whole_file(path)
                         and (astdiff.symbol_source(current_text, target.split("#", 1)[1], path=path) is not None
                              or not astdiff.parses(current_text, path=path)))
        if a["result"] != "fresh" and says in drift_io.BROKEN_CODES and not lost_by_drift:
            moved = moves(code, doc, target, binding, index) if binding.members else {}
            if moved and all(moved.values()):
                state = _worse(state, CHANGED)
                # A pure move is benign, unless the note names the file the code left: then "X is in
                # src/boot.ts" became false (gravity-works seq 332, two auto-acked misses in TS Run 1).
                kind = MOVED_FROM_NAMED if _names_path(text, path) else "moved"
                findings.append(Finding(target, path, binding.qualnames[0] if binding.qualnames else target,
                                        kind, None, None, lines, None, "now in " + ", ".join(sorted({d for d in moved.values() if d}))))
            else:
                state = _worse(state, BROKEN)
                findings.append(Finding(target, path, binding.qualnames[0] if binding.qualnames else target,
                                        "anchor-missing", None, None, lines, None, says))
            continue
        by_key = "#" not in target and _by_key(path, stamp.mentions.get(target, []), cfg)
        if by_key and not any(binding.qualnames):
            continue  # the bare path of a JSON or TOML file: it is there, and that is the claim
        if current_text is not None and lang and (any(binding.qualnames) or not langs.keyed(path)) \
                and not lang.parses(path, current_text):
            if lang.unparseable_is_changed:
                if a["result"] != "fresh":
                    state = _worse(state, CHANGED)
                    findings.append(Finding(target, path, "", "file", None, None, lines, None,
                                            "it can't be parsed here, so its keys can't be compared"))
                continue
            # Mid-edit file: fail closed rather than report every symbol as removed.
            state = _worse(state, UNKNOWN)
            if (why := f"{PARSE_ERROR}: {path}") not in reasons:
                reasons.append(why)
            continue
        deco_now = astdiff.decorator_hash(current_text or "", target.split("#", 1)[1], path=path) if "#" in target and current_text else ""
        # The member hashes are authoritative for what the note mentions: drift's fingerprint is the
        # trigger for symbols, but it does not see everything (a line added inside a string constant
        # left a file anchor `fresh` in 1b t5), so compare members whether or not drift flagged.
        changed_members: list[str] = []
        if binding.members and current_text is not None:
            changed_members = [q for q, h in binding.members.items()
                               if not astdiff.member_matches(h, current_text, q, path=path)]
        if by_key and not changed_members and all(q in binding.members for q in binding.qualnames if q):
            continue  # another key changed
        if a["result"] != "fresh" or deco_now != binding.deco or changed_members:
            state = _worse(state, CHANGED)
            findings.extend(_findings_for(ws, code, doc, target, binding, text, stamp, current_text))
    warnings = [f"mentions `{d}`, which does not exist in src" for d in stamp.dangling]
    report = Report(note, state, reasons, findings, stamp, warnings)
    if edited:
        if state not in (CHANGED, BROKEN) or _mechanical(report):  # with what couldn't be compared, or a stamp for the text would cover that
            return Report(note, UNKNOWN, [EDITED, *reasons], stamp=latest)
        report.reasons.insert(0, EDITED)
    return report


def _is_what_was_checked(git_repo: Path, content: bytes, target: str, b: st.Binding) -> bool:
    """Whether this version of a file has what the binding was made from, as far as the note names it."""
    path, _, top = target.partition("#")
    if langs.backend_for(path) and b.members:  # drift's fingerprint leaves out decorators, so it can't tell alone
        src = content.decode("utf-8", "replace")
        return (not top or astdiff.decorator_hash(src, top, path=path) == b.deco) \
            and all(astdiff.member_matches(h, src, q, path=path) for q, h in b.members.items())
    return drift_io.fingerprint(target, content, git_repo) == b.sig


def _still_named(b: st.Binding, raws: list[list[Any]], text: str, again: list[mn.Mention]) -> st.Binding:
    """Without the names that an edit took out of the note: another one of the same file may still be in it, or the same one written
    in another way (`again`)."""
    def last(raw: str) -> set[str]:
        return {names_in(m)[-1] for m in mn.mentions(f"`{raw}`")}

    here = {raw for raw, _line in raws if f"`{raw}`" in text}
    gone = {name for raw, _line in raws if raw not in here for name in last(raw)} - {name for raw in [*here, *(m.raw for m in again)] for name in last(raw)}
    kept = [q for q in b.qualnames if q.rsplit(".", 1)[-1] not in gone]
    return replace(b, qualnames=kept, members={q: h for q, h in b.members.items() if q in kept}) if kept else b


def waited(repo: Path, r: Report, changed: list[str], refs: list[str]) -> list[str]:
    """What the note already waited on before the commit that changes `changed`: findings that its own
    changes don't explain, because the code at one of `refs` was no longer what was checked either."""
    out = set()
    for f in r.findings:
        b = r.stamp.bindings.get(f.target) if r.stamp else None
        if f.path in changed:
            b = b and replace(b, members={q: h for q, h in b.members.items() if q == f.qualname} or b.members)
            then = [gitx.blob_bytes(repo, ref, f.path) for ref in refs] if b else []
            if not any(b and content is not None and not _is_what_was_checked(repo, content, f.target, b) for content in then):
                continue
        out.add(f"{f.path}#{f.qualname}" if f.qualname else f.path)
    return sorted(out)


def was_waiting(records: RecordStore, note: str, code: CodeView) -> bool:
    """Whether HEAD has other code than this note was last checked against. Quick: no drift, no index. `code`: the one that `check`
    gets, or after a merge it takes another branch's stamp for what was checked than this does."""
    repo = records.ws.git_root
    s = records.stamps.latest(note) and records.standing(note, code)
    if not s or s.snapshot:
        return False
    then = gitx.blobs(repo, [f"HEAD:{p}" for p in s.paths()])
    return any((src := then.get(f"HEAD:{t.split('#', 1)[0]}")) is None or not _is_what_was_checked(repo, src.encode(), t, b)
               for t, b in s.bindings.items() if not s.strayed(t))


def _look(ws: Workspace, target: str, sig: str) -> dict[str, Any]:
    """What `drift check` would say of a target if drift.lock had this fingerprint for it."""
    repo, (path, _, symbol) = ws.files_root, target.partition("#")
    if not (repo / path).is_file():
        return {"result": "stale", "reason": {"code": "file_not_found"}}
    if drift_io.fingerprint(target, (repo / path).read_bytes(), ws.git_root) == sig:
        return {"result": "fresh"}
    src = (repo / path).read_text(encoding="utf-8", errors="replace") if symbol else ""
    gone = symbol and astdiff.parses(src, path=path) and astdiff.symbol_source(src, symbol, path=path) is None
    return {"result": "stale", "reason": {"code": "symbol_not_found" if gone else None}}


_ALL_OF = re.compile(r"#\*(:\d+)?\s*$")  # `package.json#*`: every change counts


def _by_key(path: str, raws: list[list[Any]], cfg: config.Config) -> bool:
    """Whether this whole-file binding stands for the keys the note names, plus the claim that the file is
    there (P42). Read from the note's own words, so it holds for stamps made before the rule."""
    whole = cfg.path_anchors == "file" or any(_ALL_OF.search(raw) for raw, _ in raws)
    return langs.keyed(path) is not None and not whole


ARRIVED = "arrived"  # the note says something isn't there until this name exists, and now it does


def _arrived(doc: str, text: str, stamp: st.Stamp, idx: Callable[[], sy.SymbolIndex]) -> list[Finding]:
    """Claims that expired (P49): "No export command yet, until `run_export()`" was true when it was stamped,
    because the name resolved to nothing. Any other mention that starts to resolve is only bound (P44). A plain
    word has to be the name of something by itself: "polls until `deadline` passes" is about no class that has a
    field of that name."""
    waiting = {raw: lines for raw, lines in mn.awaited(text).items() if raw in stamp.unresolved}
    if not waiting:
        return []
    out: list[Finding] = []
    seen: set[str] = set()
    for r in sy.resolve_note(doc, text, idx(), mn.mentions(text)):
        if r.mention.raw in waiting and r.mention.raw not in seen and sy.expired(r):
            seen.add(r.mention.raw)
            c = r.candidates[0]
            out.append(Finding(c.drift_target, c.path, c.qualname, ARRIVED, None, None, waiting[r.mention.raw], None, f"`{r.mention.raw}`"))
    return out


ACTION_VERSIONS = "action-versions"  # a GitHub workflow uses other versions of the same actions, and is otherwise the same
MECHANICAL_KINDS = frozenset({astdiff.UNCHANGED, astdiff.COMMENT_ONLY, "moved", ACTION_VERSIONS})


def _file_finding(target: str, path: str, was_src: str | None, now_src: str | None, lines: list[int], base: str | None,
                  text: str | None = None) -> Finding:
    """A whole-file anchor's finding: comment/format-only across the whole TS module is benign, and so are other
    versions of the actions in a workflow, if the project lets those through: then `text` is the note's."""
    if was_src is not None and now_src is not None and (versions := workflows.only_versions(path, was_src, now_src)):
        passes = text is not None and not workflows.writes_one(text, path, was_src, now_src)
        return Finding(target, path, "", ACTION_VERSIONS if passes else "file", None, None, lines, base, f"only the versions of actions: {versions}")
    if (whole := langs.whole_file(path)) and was_src is not None and now_src is not None:
        a, b = whole.file_hash(path, was_src), whole.file_hash(path, now_src)
        if a is not None and a == b:
            return Finding(target, path, "", astdiff.COMMENT_ONLY, None, None, lines, base,
                           "the whole file: comments/formatting only")
    return Finding(target, path, "", "file", None, None, lines, base, "file changed")


MOVED_FROM_NAMED = "moved-from-named-file"  # not mechanical: the note names the file the code left
_OF_ALL = frozenset({"anchor-missing", MOVED_FROM_NAMED, "file"})  # findings about all that the note has there, whatever name they carry


def finding_lines(text: str, stamp: st.Stamp, f: Finding) -> list[int]:
    """All lines of a note's body that a finding is about. `note_lines` has those of every name that the note has for that piece of code: the
    line about `Store.load` too when it is `Store.save` that changed. And where an edit put a line with the same name in the place of an older
    one, it has only the new line."""
    raws, lines = [raw for raw, _line in stamp.mentions.get(f.target, [])], {*f.note_lines}
    if f.kind == ARRIVED:  # about what waited for it, and `note_lines` has only that
        raws = []
    elif f.qualname and f.kind not in _OF_ALL:
        binding = stamp.bindings.get(f.target)
        quals = {f.qualname, *(q for q in (binding.qualnames if binding else ()) if q)}
        if its := [raw for raw in raws if f.qualname in _about(raw, quals, f.target)]:
            raws, lines = its, set()
    in_note, spans = text.splitlines(), [re.compile(rf"(?<!`)`{re.escape(raw)}`(?!`)") for raw in raws]
    lines |= {n for n, l in enumerate(in_note, 1) if any(span.search(l) for span in spans)}
    head = mn.frontmatter_end(in_note)
    return sorted(n for n in lines if n > head)


def _about(raw: str, quals: set[str], target: str) -> set[str]:
    """Which of the names that a note has for this target a mention stands for: those that have the most parts in common with it, counted from
    the end (`Store.load`, `load()`, `store.load()`). `path#name` is that name and no other. One that has nothing in common with any is the
    target's other name, or it is a path, which stands for what its file exports by default. A target that is a whole file doesn't say what
    that is called: mostly as the file is."""
    said = [m for m in mn.mentions(f"`{raw}`") if m.symbol or m.kind != mn.PATH]  # `package.json` is about no key `json`
    if exact := {q for m in said for q in quals if q == m.symbol}:
        return exact

    def in_common(a: list[str], b: list[str]) -> int:
        return len([*itertools.takewhile(lambda parts: parts[0] == parts[1], zip(reversed(a), reversed(b)))])

    shared = {q: max((in_common(q.split("."), names_in(m)) for m in said), default=0) for q in quals}
    if most := max(shared.values()):
        return {q for q, n in shared.items() if n == most}
    path, _, top = target.partition("#")
    return {top} if top or not (module := langs.linking(path)) else {"default", module.default_alias(path) or ""}


def _names_path(text: str, path: str) -> bool:
    """Whether the note mentions `path` (or a suffix of it, `boot.ts`) as a path in backticks."""
    return any(is_path_of(m, path) for m in mn.mentions(text) if m.kind == mn.PATH)


def _mechanical(r: Report) -> bool:
    return r.state == CHANGED and bool(r.findings) and all(f.kind in MECHANICAL_KINDS for f in r.findings)


def mechanically_benign(r: Report) -> bool:
    """True when every finding is provably benign to the mentioned members: comment/docstring-only
    edits, verified pure moves, or 'the class changed elsewhere'. Such a report can be acked
    mechanically with a recorded reason; it must never be treated as fresh silently. Not with a reason beside the findings: that is
    code which wasn't compared, and an ack would cover it too."""
    return _mechanical(r) and not r.reasons


class ReportDisposition(Enum):
    """What a report asks of whom. A command says or does the same about every note with the same one."""

    FRESH = "fresh"
    FOUND_UNCHECKED = "found-unchecked"  # fresh, but bound as it was found: the code hasn't changed, and nobody has ever read the note against it
    BENIGN = "benign"  # the change can't have made the note wrong: the next commit or `ack` records it
    ACTIONABLE = "actionable"  # somebody has to read it
    UNPARSED = "unparsed"  # nothing is known against it, but a file that it names can't be read here
    EDITED_UNCOMMITTED = "edited-uncommitted"  # the commit that contains the edit stamps it
    UNCOVERED = "uncovered"  # no stamp is about its text, and no commit is going to make one: `ack` does. Its code is as it was
    UNBOUND = "unbound"  # it names no code
    SNAPSHOT = "snapshot"  # a dated record
    CHECKER_ERROR = "checker-error"  # drift didn't run, so nothing was checked
    UNKNOWN = "unknown"  # nothing can be said, for a reason of its own: the note is gone or was never stamped, or drift leaves code of it out

    @property
    def holds(self) -> bool:
        """Whether nothing is known against the note."""
        return self in (ReportDisposition.FRESH, ReportDisposition.FOUND_UNCHECKED, ReportDisposition.UNBOUND, ReportDisposition.UNPARSED)


def classify_report(r: Report, *, editing: bool = False) -> ReportDisposition:
    """`editing`: the note has an edit that isn't committed."""
    whys = {x.split(": ", 1)[0] for x in r.reasons}
    if CHECKER_ERROR in whys:
        return ReportDisposition.CHECKER_ERROR
    if r.state == SNAPSHOT:
        return ReportDisposition.SNAPSHOT
    if mechanically_benign(r):
        return ReportDisposition.BENIGN
    if r.state in (CHANGED, BROKEN) and not _mechanical(r):  # whatever else there is to say about it
        return ReportDisposition.ACTIONABLE
    if r.state == FRESH:
        return ReportDisposition.FOUND_UNCHECKED if r.stamp and r.stamp.reason == st.FOUND else ReportDisposition.FRESH
    # Nothing is known against the note. What isn't known decides, and first of all whether there is code that wasn't compared.
    if whys and whys <= {EDITED, WAS_DATED}:
        return ReportDisposition.EDITED_UNCOMMITTED if editing else ReportDisposition.UNCOVERED
    if PARSE_ERROR in whys and whys <= {PARSE_ERROR, EDITED, UNBOUND}:
        return ReportDisposition.UNPARSED
    return ReportDisposition.UNBOUND if whys == {UNBOUND} else ReportDisposition.UNKNOWN


def unparsed_files(r: Report) -> list[str]:
    """The files that a note names and that can't be read here, whatever is known about the others."""
    return [x.removeprefix(f"{PARSE_ERROR}: ") for x in r.reasons if x.startswith(f"{PARSE_ERROR}: ")]


def mechanical_reason(r: Report) -> str:
    return "mechanical: " + ", ".join(sorted({f.detail if f.kind == ACTION_VERSIONS else f.kind for f in r.findings}))


def let_through(rs: list[Report]) -> list[str]:
    """Why each of these reports, all mechanically benign, needs nobody: a line for each reason, with the notes."""
    versions = {r.note: "; ".join(dict.fromkeys(f.detail.split(": ", 1)[1] for f in r.findings if f.kind == ACTION_VERSIONS)) for r in rs}
    same = [n for n, v in versions.items() if not v]
    out = [f"nothing they say changed: {', '.join(same)}"] if same else []
    for v in dict.fromkeys(filter(None, versions.values())):
        out.append(f"only the versions of a workflow's actions changed ({v}), which `action_versions` in config.json lets through: "
                   + ", ".join(n for n, w in versions.items() if w == v))
    return out


def _worse(a: str, b: str) -> str:
    order = {FRESH: 0, UNKNOWN: 1, CHANGED: 2, BROKEN: 3}
    return a if order[a] >= order[b] else b


def _times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def _findings_for(ws: Workspace, code: CodeView, doc: str, target: str, binding: st.Binding, text: str, stamp: st.Stamp,
                  now_src: str | None) -> list[Finding]:
    repo, cfg = ws.files_root, ws.config
    path = target.split("#", 1)[0]
    base, was_src = stamped_source(code, doc, target, binding)
    if now_src is None and workflows.FILE.fullmatch(path) and (repo / path).is_file():
        now_src = (repo / path).read_text(encoding="utf-8", errors="replace")
    lines = _note_lines(text, stamp.mentions.get(target, []))
    # `ci.yml#*` asks for every change: no version is a harmless one there.
    says = text if cfg.action_versions == "pass" and not any(raw.endswith("#*") for raw, _ in stamp.mentions.get(target, [])) else None
    quals = binding.qualnames or ([target.split("#", 1)[1]] if "#" in target else [])
    if "#" not in target and _by_key(path, stamp.mentions.get(target, []), cfg):
        quals = [q for q in quals if q]

    def sx(src: str | None, q: str) -> str | None:
        return astdiff.symbol_source(src or "", q, path=path)

    out: list[Finding] = []
    if not quals or quals == [""]:  # whole-file anchor with nothing specific mentioned
        out.append(_file_finding(target, path, was_src, now_src, lines, base, says))
        return out
    top = target.split("#", 1)[1] if "#" in target else path.rsplit("/", 1)[-1]
    for q in quals:
        if not q:  # the note names the whole file (a small module): any change in it is the note's concern
            if was_src is None or was_src != now_src:
                out.append(_file_finding(target, path, was_src, now_src, lines, base, says))
            continue
        member_same = bool(binding.members.get(q)) and astdiff.member_matches(binding.members[q], now_src, q, path=path)
        if member_same:
            # The member hash is what a mention depends on (a class's shell, a function's substance):
            # if it is unchanged the change is benign by construction, whatever a full-AST diff says
            # (a class mention must not flag when only an unmentioned method body changed — 1b, t6).
            ch = astdiff.Change(astdiff.UNCHANGED, sx(was_src, q) if was_src else None, sx(now_src, q))
        elif was_src is not None:
            ch = astdiff.classify(was_src, now_src, q, path=path)
            if ch.kind in (astdiff.UNCHANGED, astdiff.COMMENT_ONLY) and q in binding.members:
                # The member hash says this changed; the source text must not overrule it, or the gate would ack a real
                # change as benign.
                ch = astdiff.Change(astdiff.BODY, ch.was, ch.now)
        else:
            ch = astdiff.Change("unknown-base", None, sx(now_src, q))
        detail = ""
        if ch.kind == astdiff.UNCHANGED:
            if was_src is None:
                detail = f"{q} unchanged (comments/formatting or elsewhere in {top}; no committed base yet)"
            elif "#" not in target:
                detail = f"{top} changed elsewhere; {q} unchanged"
            elif q != top:
                top_ch = astdiff.classify(was_src, now_src, top, path=path)
                detail = f"{top} changed elsewhere ({top_ch.kind}); {q} unchanged"
            elif astdiff.classify(was_src, now_src, q, path=path).kind in (astdiff.UNCHANGED, astdiff.COMMENT_ONLY):
                detail = f"{q} unchanged in substance (comments/formatting only)"
            else:  # a class whose shell is unchanged: the edit is inside members the note doesn't name
                detail = f"{q} unchanged where the note depends on it (its shell); the change is inside members it doesn't name"
        elif ch.was and ch.now and (n := astdiff.definitions(was_src, q, path=path)) != (m := astdiff.definitions(now_src, q, path=path)):
            detail = f"defined {_times(m)} in the file now, {_times(n)} before"
        out.append(Finding(target, path, q, ch.kind, ch.was, ch.now, lines, base, detail))
    return out
