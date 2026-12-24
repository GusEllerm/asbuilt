"""`asbuilt coverage`: the coverage signal (D13) — which of a vault's code claims are anchored.

Per note: anchored mentions (bound to a symbol or file), dangling mentions (code-like names that
resolve to nothing: stale names), other unresolved mentions, and whether the note is stamped.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import config, drift_io, mentions as mn, names, stamp as stp, stamps as st, symbols as sy


@dataclass
class NoteCoverage:
    note: str
    mentions: int
    anchored: int
    dangling: list[str]
    unresolved: int
    stamped: bool
    bindings: int
    ambiguous: list[str] = field(default_factory=list)  # names in several files, so not anchored: what to write instead
    waiting: list[str] = field(default_factory=list)  # names that would bind now, but the note's stamp doesn't have
    later: dict[str, list[str]] = field(default_factory=dict)  # words that `rebind` leaves, since the code came after the note → what to write for that code
    untracked: dict[str, list[str]] = field(default_factory=dict)  # mention → files git doesn't track yet that resolve it

    @property
    def ratio(self) -> float:
        return self.anchored / self.mentions if self.mentions else 0.0


def coverage(repo: str | Path, vault_rel: str, git_repo: str | Path | None = None) -> list[NoteCoverage]:
    """`git_repo`: the repository, when `repo` is a copy of its files."""
    repo = Path(repo)
    vault = repo / vault_rel
    idx = sy.index(repo, "WORKTREE")
    for lang in sorted(idx.unavailable):
        print(f"warning: {lang} files present but not parseable here; their mentions read as unresolved")
    mode = stp.path_anchor_mode(repo)
    # New code that isn't `git add`ed yet is invisible to the index (stamping reads the committed tree), so
    # mentions of it read as unresolved. Resolve against the untracked files too, to say so.
    idx_u = sy.index(repo, "WORKTREE", untracked=True) if _has_untracked_code(repo) else None
    all_stamps, lock = st.load(vault), drift_io.lock(repo)
    out: list[NoteCoverage] = []
    for p in sorted(vault.rglob("*.md")):
        if names.in_hidden(p.relative_to(vault)):
            continue
        note = str(p.relative_to(vault))
        text = p.read_text(encoding="utf-8")
        if config.is_snapshot(repo, note, text):
            out.append(NoteCoverage(note, 0, 0, [], 0, True, 0))  # snapshots are out of scope by declaration
            continue
        ms = mn.mentions(text)
        latest = all_stamps.standing(vault, vault_rel, note, lock)
        before = latest.meant() if latest else {}
        res = sy.resolve_note(f"{vault_rel}/{note}", text, idx, ms, before)
        # Anchored is what the gate checks: what the stamp binds, or, if there is none of this text, what it would.
        would = {r.mention.raw for r in res if any(stp.binds(r, c, mode=mode, idx=idx, vault_rel=vault_rel) for c in r.candidates)}
        stamped = latest is not None and latest.note_hash == st.note_hash(text)
        anchored = sum(1 for m in ms if m.raw in (before.keys() if stamped else would))
        # What `rebind` would do about it, so that it is asked; or what the stamp of an edit would.
        plan = stp.plan(repo, f"{vault_rel}/{note}", text, idx, latest, vault_rel=vault_rel, rules=True,
                        git_repo=Path(git_repo or repo)) if stamped else None
        several = plan or stp.plan(repo, f"{vault_rel}/{note}", text, idx, latest, vault_rel=vault_rel)
        unresolved = [r for r in res if r.status == sy.UNRESOLVED and r.mention.raw not in several.bound]
        waiting = plan.bound - before.keys() if plan else set()
        left = {raw: where for raw, where in plan.left.items() if raw not in before} if plan else {}
        dangling = sorted({r.mention.raw for r in unresolved if stp._code_like(r.mention)})
        pending: dict[str, list[str]] = {}
        if idx_u is not None and unresolved:
            for r, r2 in zip(res, sy.resolve_note(f"{vault_rel}/{note}", text, idx_u, ms, before)):
                if r.status == sy.UNRESOLVED and r2.status != sy.UNRESOLVED:
                    files = sorted({c.path for c in r2.candidates if c.path not in idx.files and c.path not in idx.all_files})
                    if files:
                        pending[r.mention.raw] = files
        ambiguous = stp.ambiguous_lines(note, [r for r in several.ambiguous if not (plan and r.mention.raw in before)], limit=100)[1:]
        out.append(NoteCoverage(note, len(ms), anchored, dangling, len(unresolved) - len(dangling),
                                stamped, len(latest.bindings) if latest else 0, [l.strip() for l in ambiguous],
                                sorted(waiting), left, pending))
    return out


def _has_untracked_code(repo: Path) -> bool:
    from . import gitx
    try:
        files = gitx.paths(repo, "ls-files", "--others", "--exclude-standard")
    except gitx.GitError:
        return False
    return any(sy.is_code(f) or f.endswith((".json", ".jsonc")) for f in files)


def report(rows: list[NoteCoverage], as_json: bool = False) -> str:
    if as_json:
        return json.dumps([r.__dict__ | {"ratio": round(r.ratio, 2)} for r in rows], indent=1)
    lines = [f"{'ment':>5} {'anch':>5} {'cov':>5} {'dang':>5} {'stamp':>5}  note"]
    tm = ta = 0
    for r in rows:
        lines.append(f"{r.mentions:5} {r.anchored:5} {r.ratio:5.0%} {len(r.dangling):5} {'yes' if r.stamped else 'no':>5}  {r.note}")
        tm += r.mentions; ta += r.anchored
    lines.append(f"{tm:5} {ta:5} {ta / tm if tm else 0:5.0%} {'':5} {'':5}  TOTAL")
    amb = [(r.note, a) for r in rows for a in r.ambiguous]
    if amb:
        lines.append(f"\n{len(amb)} name(s) defined in several files, so nothing checks them. Write the one you mean:")
        lines += [f"  {n} {a}" for n, a in amb[:40]]
        if len(amb) > 40:
            lines.append(f"  … {len(amb) - 40} more")
    waiting = [(r.note, m) for r in rows for m in r.waiting]
    if waiting:
        lines.append(f"\n{len(waiting)} name(s) that nothing checks yet, though their code is here; `asbuilt rebind` binds them:")
        lines += [f"  {n}: `{m}`" for n, m in waiting[:40]]
        if len(waiting) > 40:
            lines.append(f"  … {len(waiting) - 40} more")
    later = [(r.note, m, w) for r in rows for m, w in sorted(r.later.items())]
    if later:
        lines.append(f"\n{len(later)} word(s) that are also the name of code written after the note, so nothing binds them. Where the note means "
                     "that code, write:")
        lines += [f"  {n}: `{m}` → " + " or ".join(f"`{x}`" for x in w[:3]) + (f" or {len(w) - 3} more" if len(w) > 3 else "") for n, m, w in later[:40]]
        if len(later) > 40:
            lines.append(f"  … {len(later) - 40} more")
    pending = {(r.note, m): fs for r in rows for m, fs in r.untracked.items()}
    dang = [(r.note, d) for r in rows for d in r.dangling if (r.note, d) not in pending]
    if dang:
        lines.append("\nDangling (code-like mentions that resolve to nothing — stale names?):")
        lines += [f"  {n}: `{d}`" for n, d in dang[:40]]
        if len(dang) > 40:
            lines.append(f"  … {len(dang) - 40} more")
    if pending:
        files = sorted({f for fs in pending.values() for f in fs})
        notes = {n for n, _ in pending}
        lines.append(f"\n{len(pending)} mention(s) in {len(notes)} note(s) resolve only against files git doesn't track yet; "
                     f"`git add` them and they will bind: " + ", ".join(files[:8]) + (f" … (+{len(files) - 8})" if len(files) > 8 else ""))
    return "\n".join(lines)
