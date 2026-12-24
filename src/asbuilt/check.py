"""The freshness check: state machine (design §6.5) plus findings with was/now.

`check` never writes anything.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import astdiff, config, configkeys, drift_io, gitx, mentions as mn, stamps as st, ts

FRESH, CHANGED, BROKEN, UNKNOWN, SNAPSHOT = "fresh", "changed", "broken", "unknown", "snapshot"
EDITED = "edited-since-stamp"  # UNKNOWN: the note's text is not what its stamp vouched for
CHECKER_ERROR = "checker-error"  # UNKNOWN: drift is missing or failed, so nothing was checked
NO_STAMP = "stamp-missing"  # CHANGED: drift.lock binds the note, but nothing says what it was checked against
WAS_DATED = "it was a dated record when it was stamped, and no longer is"  # UNKNOWN: so it binds nothing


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
    refined: list[str] = field(default_factory=list)  # anchors drift flagged but the mentioned members are unchanged

    def to_dict(self) -> dict:
        return {
            "note": self.note, "state": self.state, "reasons": self.reasons,
            "findings": [f.__dict__ for f in self.findings],
            "stamped": self.stamp.stamped if self.stamp else None,
            "warnings": self.warnings, "refined": self.refined,
        }


def _doc_path(vault_rel: str, note: str) -> str:
    return f"{vault_rel}/{note}" if vault_rel else note


def _note_lines(text: str, raws: list[list]) -> list[int]:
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


def check(repo: str | Path, vault_rel: str, note: str, drift_json: dict | None = None,
          text: str | None = None, all_stamps: st.Stamps | None = None, idx=None,
          refine: bool = False, git_repo: str | Path | None = None, compare_edited: bool = False) -> Report:
    """`text` overrides the note's on-disk content (the replay harness passes the pre-edit text
    to ask whether the old note was wrong about the new code).
    `refine=True` suppresses a drift flag when none of the mentioned members changed (run-2 mode:
    −40% flags, −25% real catches). Default is annotation: the flag stands, the findings say which
    mentioned members changed, or that the change is elsewhere in the class (D13).
    `idx`: the tree's symbol index, or a function that makes it, called only for notes that need it.
    `git_repo` points at the repository for git operations when `repo` is a snapshot without .git
    (the pre-commit index snapshot).
    `compare_edited=True` compares a note edited since its stamp with what the stamp covered. For edits
    that are already committed (a merge that combined two, a commit with --no-verify): no commit is going
    to stamp those, and as plain `unknown` they let every later change to their code pass."""
    repo = Path(repo)
    git_repo = Path(git_repo) if git_repo else repo
    vault = repo / vault_rel
    doc = _doc_path(vault_rel, note)
    note_path = vault / note
    if text is None:
        if not note_path.exists():
            return Report(note, UNKNOWN, ["note-missing"])
        text = note_path.read_text(encoding="utf-8")
    current = st.note_hash(text)

    note_stamps = st.for_note(all_stamps if all_stamps is not None else st.load(vault), note)
    latest = st.latest(note_stamps)
    if config.is_snapshot(git_repo, note, text):
        return Report(note, SNAPSHOT, ["dated record; not checked against code"], stamp=latest)
    lock = drift_io.lock(repo)
    if not note_stamps:
        if any(d == doc for d, _ in lock):  # a merge conflict settled for one side drops the other's stamps
            return Report(note, CHANGED, [NO_STAMP])
        return Report(note, UNKNOWN, ["never-stamped"])
    edited = not any(s.note_hash == current for s in note_stamps)
    if edited and not compare_edited:
        return Report(note, UNKNOWN, [EDITED], stamp=latest)
    stamp, odd = st.vouched(note_stamps, current, lock, doc, Now(repo))
    if stamp.snapshot:
        return Report(note, UNKNOWN, [WAS_DATED], stamp=stamp)
    if not callable(idx):
        idx = functools.cache(lambda given=idx: given or _index(repo))
    if edited and (alone := {t for d, t in lock if d == doc} - {t for s in note_stamps for t in s.bindings}):
        from . import stamp as stp  # a conflict in stamps.jsonl settled for one side: what the other bound is only in the lock
        if alone & stp.plan(git_repo, doc, text, idx(), stamp, vault_rel=vault_rel).quals.keys():
            return Report(note, CHANGED, [NO_STAMP], stamp=stamp)
    arrived = _arrived(repo, doc, text, stamp, idx)
    if not stamp.bindings:
        if arrived:
            return Report(note, CHANGED, [EDITED] if edited else [], arrived, stamp)
        return Report(note, UNKNOWN, [EDITED if edited else "unbound"], stamp=latest if edited else stamp)

    try:
        dj = drift_json if drift_json is not None else drift_io.check_json(repo)
    except drift_io.DriftError as e:
        return Report(note, UNKNOWN, [f"{CHECKER_ERROR}: {e}"], stamp=stamp)
    anchors = drift_io.anchors_for(dj, doc)
    if anchors is None and any(d == doc for d, _ in lock):
        return Report(note, UNKNOWN, ["doc-not-in-drift-output"], stamp=stamp)
    by_target = {a["identity"]: a for a in anchors or ()}

    state = CHANGED if arrived else FRESH
    reasons: list[str] = []
    findings: list[Finding] = arrived
    refined: list[str] = []
    cfg = config.load(git_repo)
    for target, binding in stamp.bindings.items():
        a = by_target.get(target)
        path = target.split("#", 1)[0]
        if cfg.get("ignore_paths") and config.ignored(git_repo, path, cfg):
            continue  # declared out of scope after this stamp was made: takes effect without re-stamping
        raws = stamp.mentions.get(target, [])
        if stamp.strayed(target):
            continue
        lines = _note_lines(text, raws)
        if not lines and (edited or raws):
            continue  # an edit removed the mention
        if edited:
            binding = _still_named(binding, raws, text)
        if a is None and (doc, target) in lock:
            state = _worse(state, UNKNOWN)
            reasons.append(f"anchor-not-in-drift-output: {target}")
            continue
        if a is None or target in odd:  # drift.lock lost the binding, or has another: compare with the stamp's
            a = _look(repo, target, binding.sig)
        code = (a.get("reason") or {}).get("code")
        # Only code and config files are read as text: a note may bind an image, which has no text.
        current_text = (repo / path).read_text(encoding="utf-8", errors="replace") \
            if _parsed(path) and (repo / path).is_file() else None
        # drift reports a TS symbol missing when it can no longer parse the file (JSX added to a .js
        # file); if asbuilt still finds it there, it is a change to compare, not a broken anchor. If asbuilt
        # can't parse it either, nothing says that the symbol is gone.
        lost_by_drift = (code == "symbol_not_found" and "#" in target and ts.is_ts(path)
                         and (astdiff.symbol_source(current_text, target.split("#", 1)[1], path=path) is not None
                              or not astdiff.parses(current_text, path=path)))
        if a["result"] != "fresh" and code in drift_io.BROKEN_CODES and not lost_by_drift:
            moved = moves(git_repo, doc, target, binding, idx) if binding.members else {}
            if moved and all(moved.values()):
                state = _worse(state, CHANGED)
                # A pure move is benign, unless the note names the file the code left: then "X is in
                # src/boot.ts" became false (gravity-works seq 332, two auto-acked misses in TS Run 1).
                kind = MOVED_FROM_NAMED if _names_path(text, path) else "moved"
                findings.append(Finding(target, path, binding.qualnames[0] if binding.qualnames else target,
                                        kind, None, None, lines, None, "now in " + ", ".join(sorted(set(moved.values())))))
            else:
                state = _worse(state, BROKEN)
                findings.append(Finding(target, path, binding.qualnames[0] if binding.qualnames else target,
                                        "anchor-missing", None, None, lines, None, code))
            continue
        by_key = "#" not in target and _by_key(path, stamp.mentions.get(target, []), cfg)
        if by_key and not any(binding.qualnames):
            continue  # the bare path of a JSON or TOML file: it is there, and that is the claim
        if current_text is not None and _parsed(path) and (any(binding.qualnames) or not configkeys.keyed(path)) \
                and not astdiff.parses(current_text, path=path):
            if configkeys.keyed(path):  # broken, or newer syntax than this Python reads: any change may be to the key
                if a["result"] != "fresh":
                    state = _worse(state, CHANGED)
                    findings.append(Finding(target, path, "", "file", None, None, lines, None,
                                            "it can't be parsed here, so its keys can't be compared"))
                continue
            # Mid-edit file: fail closed rather than report every symbol as removed.
            state = _worse(state, UNKNOWN)
            if f"parse-error: {path}" not in reasons:
                reasons.append(f"parse-error: {path}")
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
            if binding.members and not changed_members:
                refined.append(target)
                if refine:
                    continue
            found = _findings_for(repo, doc, target, binding, text, stamp, current_text, git_repo)
            if a["result"] == "fresh" and deco_now == binding.deco and all(f.kind == astdiff.UNCHANGED for f in found):
                continue  # an old hash couldn't tell, and the text it was made from is the same
            state = _worse(state, CHANGED)
            findings.extend(found)
    warnings = [f"mentions `{d}`, which does not exist in src" for d in stamp.dangling]
    report = Report(note, state, reasons, findings, stamp, warnings, refined)
    if edited:
        if state not in (CHANGED, BROKEN) or mechanically_benign(report):
            return Report(note, UNKNOWN, [EDITED], stamp=latest)
        report.reasons.insert(0, EDITED)
    return report


def _index(repo: Path):
    from . import symbols as sy
    return sy.index(repo, "WORKTREE")


class Now:
    """The code as it is, for `stamps.vouched` to tell which of several stamps knew it."""

    def __init__(self, repo: Path):
        self.content = functools.cache(lambda path: (repo / path).read_bytes() if (repo / path).is_file() else None)

    def _source(self, target: str) -> tuple[str, str, str | None]:
        path, _, top = target.partition("#")
        content = self.content(path) if _parsed(path) else None
        return path, top, content.decode("utf-8", "replace") if content is not None else None

    def sig(self, target: str, sig: str) -> bool:
        content = self.content(target.split("#", 1)[0])
        return content is not None and drift_io.fingerprint(target, content) == sig

    def deco(self, target: str, deco: str) -> bool:
        path, top, src = self._source(target)
        return bool(top) and src is not None and astdiff.decorator_hash(src, top, path=path) == deco

    def member(self, target: str, qualname: str, h: str) -> bool:
        path, _top, src = self._source(target)
        return src is not None and astdiff.member_matches(h, src, qualname, path=path)


def _is_what_was_checked(content: bytes, target: str, b: st.Binding) -> bool:
    """Whether this version of a file has what the binding was made from, as far as the note names it."""
    path, _, top = target.partition("#")
    if _parsed(path) and b.members:  # drift's fingerprint leaves out decorators, so it can't tell alone
        src = content.decode("utf-8", "replace")
        return (not top or astdiff.decorator_hash(src, top, path=path) == b.deco) \
            and all(astdiff.member_matches(h, src, q, path=path, first=True) for q, h in b.members.items())
    return drift_io.fingerprint(target, content) == b.sig


def _still_named(b: st.Binding, raws: list[list], text: str) -> st.Binding:
    """Without the names that an edit took out of the note: another one of the same file may still be in it."""
    last = lambda raw: {re.split(r"[.#]", m.symbol or m.text)[-1] for m in mn.mentions(f"`{raw}`")}  # noqa: E731
    here = {raw for raw, _line in raws if f"`{raw}`" in text}
    gone = {name for raw, _line in raws if raw not in here for name in last(raw)} - {name for raw in here for name in last(raw)}
    kept = [q for q in b.qualnames if q.rsplit(".", 1)[-1] not in gone]
    return replace(b, qualnames=kept, members={q: h for q, h in b.members.items() if q in kept}) if kept else b


def waited(repo: Path, r: Report, changed: list[str], refs: list[str]) -> list[str]:
    """What the note already waited on before the commit that changes `changed`: findings that its own
    changes don't explain, because the code at one of `refs` was no longer what was checked either."""
    out = set()
    for f in r.findings:
        b = r.stamp.bindings.get(f.target)
        if f.path in changed:
            b = b and replace(b, members={q: h for q, h in b.members.items() if q == f.qualname} or b.members)
            then = [gitx.blob_bytes(repo, ref, f.path) for ref in refs] if b else []
            if not any(content is not None and not _is_what_was_checked(content, f.target, b) for content in then):
                continue
        out.add(f"{f.path}#{f.qualname}" if f.qualname else f.path)
    return sorted(out)


def was_waiting(repo: Path, vault_rel: str, note: str, all_stamps: st.Stamps) -> bool:
    """Whether HEAD has other code than this note was last checked against. Quick: no drift, no index."""
    s = all_stamps.latest(note) and all_stamps.standing(repo / vault_rel, vault_rel, note, drift_io.lock(repo))
    if not s or s.snapshot:
        return False
    then = gitx.blobs(repo, [f"HEAD:{p}" for p in s.paths()])
    return any((src := then.get(f"HEAD:{t.split('#', 1)[0]}")) is None or not _is_what_was_checked(src.encode(), t, b)
               for t, b in s.bindings.items() if not s.strayed(t))


def _look(repo: Path, target: str, sig: str) -> dict:
    """What `drift check` would say of a target if drift.lock had this fingerprint for it."""
    path, _, symbol = target.partition("#")
    if not (repo / path).is_file():
        return {"result": "stale", "reason": {"code": "file_not_found"}}
    if drift_io.fingerprint(target, (repo / path).read_bytes()) == sig:
        return {"result": "fresh"}
    src = (repo / path).read_text(encoding="utf-8", errors="replace") if symbol else ""
    gone = symbol and astdiff.parses(src, path=path) and astdiff.symbol_source(src, symbol, path=path) is None
    return {"result": "stale", "reason": {"code": "symbol_not_found" if gone else None}}


def _parsed(path: str) -> bool:
    return path.endswith(".py") or ts.is_ts(path) or configkeys.keyed(path)


_ALL_OF = re.compile(r"#\*(:\d+)?\s*$")  # `package.json#*`: every change counts


def _by_key(path: str, raws: list[list], cfg: dict) -> bool:
    """Whether this whole-file binding stands for the keys the note names, plus the claim that the file is
    there (P42). Read from the note's own words, so it holds for stamps made before the rule."""
    whole = cfg.get("path_anchors") == "file" or cfg.get("file_anchors") or any(_ALL_OF.search(raw) for raw, _ in raws)
    return configkeys.keyed(path) and not whole


def moves(git_repo: Path, doc: str, target: str, binding: st.Binding, idx) -> dict[str, str | None]:
    """An anchor whose code is gone from its file: where each top-level name it stands for is now, with the code
    that was stamped (the run-1 'split server.py' case; a renamed component file), or None. A file that had the
    same code before is no destination: then one of two copies was removed."""
    old_path, _, top = target.partition("#")

    @functools.cache
    def stamped() -> tuple[str | None, str | None]:
        return _stamped_source(git_repo, doc, target, binding)

    @functools.cache
    def before() -> str | None:
        """The last commit known to have it where it was."""
        at_head = gitx.blob_at(git_repo, "HEAD", old_path) or ""
        return "HEAD" if any(astdiff.symbol_source(at_head, x, path=old_path) for x in tops) else stamped()[0]

    def has(src: str | None, path: str, members: dict[str, str]) -> bool:
        for q, h in members.items():
            if astdiff.covers_first_only(h, src, q, path=path):  # that hash can't tell, so the text it was made from has to
                was = stamped()[1]
                if was is None or astdiff.member_hash(was, q, path=old_path) != astdiff.member_hash(src, q, path=path):
                    return False
            elif not astdiff.member_matches(h, src, q, path=path):
                return False
        return True

    tops = [top] if top else sorted({q.split(".", 1)[0] for q in binding.members})
    out: dict[str, str | None] = {}
    for name in tops:
        members = {q: h for q, h in binding.members.items() if q == name or q.startswith(name + ".")}
        out[name] = next((c.path for c in idx().by_qualname(name) if c.path != old_path and c.qualname == name
                          and has(idx().read(c.path), c.path, members)
                          and not (before() and has(gitx.blob_at(git_repo, before(), c.path), c.path, members))), None)
    return out


ARRIVED = "arrived"  # the note says something isn't there until this name exists, and now it does


def _arrived(repo: Path, doc: str, text: str, stamp: st.Stamp, idx) -> list[Finding]:
    """Claims that expired (P49): "No export command yet, until `run_export()`" was true when it was stamped,
    because the name resolved to nothing. Any other mention that starts to resolve is only bound (P44). A plain
    word has to be the name of something by itself: "polls until `deadline` passes" is about no class that has a
    field of that name."""
    waiting = {raw: lines for raw, lines in mn.awaited(text).items() if raw in stamp.unresolved}
    if not waiting:
        return []
    from . import symbols as sy
    out, seen = [], set()
    for r in sy.resolve_note(doc, text, idx(), mn.mentions(text)):
        if r.mention.raw in waiting and r.mention.raw not in seen and expired(r):
            seen.add(r.mention.raw)
            c = r.candidates[0]
            out.append(Finding(c.drift_target, c.path, c.qualname, ARRIVED, None, None, waiting[r.mention.raw], None, f"`{r.mention.raw}`"))
    return out


def expired(r) -> bool:
    """Whether "until" this mention is over (a `symbols.Resolution`)."""
    from . import stamp as stp, symbols as sy
    return r.status != sy.UNRESOLVED and (stp._names_code(r.mention) or any(c.qualname and "." not in c.qualname for c in r.candidates))


ACTION_VERSIONS = "action-versions"  # a GitHub workflow uses other versions of the same actions, and is otherwise the same
MECHANICAL_KINDS = frozenset({astdiff.UNCHANGED, astdiff.COMMENT_ONLY, "moved", ACTION_VERSIONS})

_WORKFLOW = re.compile(r"(.*/)?(\.github/workflows/[^/]+|action)\.ya?ml")
_VERSION, _SHA = r"[vV]?\d+(?:\.\d+)*(?:[-+][\w.]+)?", r"[0-9a-f]{40}"
# `- uses: actions/checkout@v4`, or pinned: `uses: actions/checkout@3d3c42e…  # v7.0.1`
_USES = re.compile(rf"""(\s*(?:-\s+)?uses:\s*["']?)([\w.-]+/[\w./-]+)@(?:({_SHA})|({_VERSION}))(["']?)(?:\s+#\s*({_VERSION}))?\s*""")
_ABOUT_VERSIONS = re.compile(r"\b(versions?|majors?|releases?|upgrad\w*|updat\w*|bump\w*|pin(s|ned|ning)?|tags?|latest|newer|older|newest)\b", re.I)


def _in_block_text(lines: list[str], i: int) -> bool:
    """Whether line `i` is part of a `run: |` block: there it is a script's text, not a step."""
    indent = lambda l: len(l) - len(l.lstrip())  # noqa: E731
    at = indent(lines[i])
    for l in reversed(lines[:i]):
        if l.strip() and indent(l) < at:
            at = indent(l)
            if re.search(r"(^|[\s:-])[|>][+-]?\d*[+-]?\s*(#.*)?$", l):
                return True
    return False


_PARAGRAPH = re.compile(r"\n\s*\n|\n(?=\s*(?:[-*+]|\d+[.)])\s|\s*[#|])")


def _says_version(text: str, action: str, versions: list[str]) -> bool:
    """Whether a note says something that a change between these versions of `action` could make wrong: one of them, `v5`
    or `v5.1` where one is v5 ("stay below v5"), a commit, or, in a paragraph that names the action, a number that starts
    like one of them or any word about versions."""
    owner, name = action.split("/")[:2]
    # `cache` and `checkout` are words as well.
    named = rf"(?<![\w-]){re.escape(name)}(?![\w-])" if "-" in name else rf"{re.escape(owner)}/{re.escape(name)}\b|`{re.escape(name)}`|\b{re.escape(name)}(@| action\b)"
    about = "\n".join(p for p in _PARAGRAPH.split(text) if re.search(named, p, re.I))
    if _ABOUT_VERSIONS.search(about):
        return True
    end = r"(?:[-+][\w.]+)?(?!\w|\.\d)"
    for v in versions:
        if re.fullmatch(_SHA, v):
            if v[:7] in text.lower():
                return True
            continue
        bare = v.lstrip("vV")
        major = re.match(r"\d+", bare)[0]
        if re.search(rf"(?<![\w.])v{major}(?:\.\d+)*{end}", text, re.I) or re.search(rf"(?<![\w.]){major}(?:\.\d+)*{end}", about) \
                or "." in bare and re.search(rf"(?<![\w.]){re.escape(bare)}{end}", text):
            return True
    return False


def _action_versions(path: str, was: str, now: str, text: str) -> str | None:
    """What changed, if it is only which versions of the same actions a workflow uses. That can't have made a note
    about the workflow wrong, unless the note is about versions. A commit stays a commit, and a version a version:
    `@main` is something else, and so is another repository's workflow (`uses: org/repo/.github/workflows/x.yml@v1`)."""
    a, b = was.splitlines(), now.splitlines()
    if not _WORKFLOW.fullmatch(path) or len(a) != len(b):
        return None
    out = []
    for i, (x, y) in enumerate(zip(a, b)):
        if x == y:
            continue
        old, new = _USES.fullmatch(x), _USES.fullmatch(y)
        if not old or not new or old.group(1, 2, 5) != new.group(1, 2, 5) or bool(old[3]) != bool(new[3]) or bool(old[6]) != bool(new[6]) \
                or _WORKFLOW.fullmatch(old[2]) or _in_block_text(a, i) or _says_version(text, old[2], [*filter(None, old.group(3, 4, 6) + new.group(3, 4, 6))]):
            return None
        out.append(f"{old[2]} {old[6] or old[4] or old[3][:12]} → {new[6] or new[4] or new[3][:12]}")
    return ", ".join(dict.fromkeys(out)) or None


def _file_finding(target, path, was_src, now_src, lines, base, text=None) -> Finding:
    """A whole-file anchor's finding: comment/format-only across the whole TS module is benign, and so are other
    versions of the actions in a workflow, going by the note's `text`."""
    if text is not None and was_src is not None and now_src is not None and (versions := _action_versions(path, was_src, now_src, text)):
        return Finding(target, path, "", ACTION_VERSIONS, None, None, lines, base, f"only the versions of actions: {versions}")
    if ts.is_ts(path) and was_src is not None and now_src is not None:
        a, b = ts.file_hash(path, was_src), ts.file_hash(path, now_src)
        if a is not None and a == b:
            return Finding(target, path, "", astdiff.COMMENT_ONLY, None, None, lines, base,
                           "the whole file: comments/formatting only")
    return Finding(target, path, "", "file", None, None, lines, base, "file changed")
MOVED_FROM_NAMED = "moved-from-named-file"  # not mechanical: the note names the file the code left


def _names_path(text: str, path: str) -> bool:
    """Whether the note mentions `path` (or a suffix of it, `boot.ts`) as a path in backticks."""
    from . import symbols as sy
    stem = sy._strip_ext(path)
    for m in mn.mentions(text):
        if m.kind != mn.PATH:
            continue
        t = m.text.removeprefix("./")
        if t.startswith("@"):  # a tsconfig alias (@/components/Card, @components/Card) names a path below a root
            t = t[1:].lstrip("/")
        t_stem = sy._strip_ext(t)
        if t and (path == t or path.endswith("/" + t) or stem == t_stem or stem.endswith("/" + t_stem)):
            return True
    return False


def mechanically_benign(r: Report) -> bool:
    """True when every finding is provably benign to the mentioned members: comment/docstring-only
    edits, verified pure moves, or 'the class changed elsewhere'. Such a report can be acked
    mechanically with a recorded reason; it must never be treated as fresh silently."""
    return r.state == CHANGED and bool(r.findings) and all(f.kind in MECHANICAL_KINDS for f in r.findings)


def mechanical_reason(r: Report) -> str:
    return "mechanical: " + ", ".join(sorted({f.kind for f in r.findings}))


def _worse(a: str, b: str) -> str:
    order = {FRESH: 0, UNKNOWN: 1, CHANGED: 2, BROKEN: 3}
    return a if order[a] >= order[b] else b


def _stamped_source(git_repo: Path, doc: str, target: str, binding: st.Binding) -> tuple[str | None, str | None]:
    """The file as it was when the binding was made, and the commit that has it; (None, None) if this clone's
    history doesn't. The commit that brought the binding in is only a candidate: after a merge, a rebase or
    a squash, and in a shallow clone always, it holds later changes as well, and comparing with those made
    a real change look like none (until 0.2.3)."""
    path = target.split("#", 1)[0]
    try:
        for base in gitx.diff_bases(git_repo, doc, target, binding.sig):
            raw = gitx.blob_bytes(git_repo, base, path)
            if raw is None or drift_io.fingerprint(target, raw) != binding.sig:
                continue
            src = raw.decode("utf-8", "replace")
            if all(astdiff.member_matches(h, src, q, path=path, first=True) for q, h in binding.members.items() if ":" in h):
                return base, src
    except gitx.GitError:
        pass
    return None, None


def _times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def _findings_for(repo: Path, doc: str, target: str, binding: st.Binding, text: str, stamp: st.Stamp,
                  now_src: str | None, git_repo: Path | None = None) -> list[Finding]:
    git_repo = git_repo or repo
    path = target.split("#", 1)[0]
    base, was_src = _stamped_source(git_repo, doc, target, binding)
    if now_src is None and _WORKFLOW.fullmatch(path) and (repo / path).is_file():
        now_src = (repo / path).read_text(encoding="utf-8", errors="replace")
    lines = _note_lines(text, stamp.mentions.get(target, []))
    # `ci.yml#*` asks for every change: no version is a harmless one there.
    says = None if any(raw.endswith("#*") for raw, _ in stamp.mentions.get(target, [])) else text
    quals = binding.qualnames or ([target.split("#", 1)[1]] if "#" in target else [])
    if "#" not in target and _by_key(path, stamp.mentions.get(target, []), config.load(git_repo)):
        quals = [q for q in quals if q]
    sx = lambda src, q: astdiff.symbol_source(src or "", q, path=path)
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
            h = binding.members.get(q, "")
            if ch.kind in (astdiff.UNCHANGED, astdiff.COMMENT_ONLY) and ":" in h and not astdiff.covers_first_only(h, now_src, q, path=path):
                # The member hash (current scheme) says this changed; the source text must not overrule it,
                # or the gate would ack a real change as benign. 0.1's bare Python hashes, which have no
                # scheme to say what they cover, and those of a first definition are left to the text.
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
