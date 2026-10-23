"""`livedocs coverage`: the coverage signal (D13) — which of a vault's code claims are anchored.

Per note: anchored mentions (bound to a symbol or file), dangling mentions (code-like names that
resolve to nothing: stale names), other unresolved mentions, and whether the note is stamped.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import config, mentions as mn, stamp as stp, stamps as st, symbols as sy


@dataclass
class NoteCoverage:
    note: str
    mentions: int
    anchored: int
    dangling: list[str]
    unresolved: int
    stamped: bool
    bindings: int
    untracked: dict[str, list[str]] = field(default_factory=dict)  # mention → files git doesn't track yet that resolve it

    @property
    def ratio(self) -> float:
        return self.anchored / self.mentions if self.mentions else 0.0


def coverage(repo: str | Path, vault_rel: str) -> list[NoteCoverage]:
    repo = Path(repo)
    vault = repo / vault_rel
    idx = sy.index(repo, "WORKTREE")
    for lang in sorted(idx.unavailable):
        print(f"warning: {lang} files present but not parseable here; their mentions read as unresolved")
    mode = stp.path_anchor_mode(repo)
    # New code that isn't `git add`ed yet is invisible to the index (stamping reads the committed tree), so
    # mentions of it read as unresolved. Resolve against the untracked files too, to say so.
    idx_u = sy.index(repo, "WORKTREE", untracked=True) if _has_untracked_code(repo) else None
    all_stamps = st.load(vault)
    out: list[NoteCoverage] = []
    for p in sorted(vault.rglob("*.md")):
        if ".obsidian" in p.parts or ".livedocs" in p.parts:
            continue
        note = str(p.relative_to(vault))
        text = p.read_text(encoding="utf-8")
        if config.is_snapshot(repo, note, text):
            out.append(NoteCoverage(note, 0, 0, [], 0, True, 0))  # snapshots are out of scope by declaration
            continue
        ms = mn.mentions(text)
        res = sy.resolve_note(f"{vault_rel}/{note}", text, idx, ms)
        # Anchored = stamping would bind it (the same rule), so the number is what the gate checks.
        anchored = sum(1 for r in res if any(stp.binds(r, c, mode=mode, idx=idx, vault_rel=vault_rel) for c in r.candidates))
        unresolved = [r for r in res if r.status == sy.UNRESOLVED]
        dangling = sorted({r.mention.raw for r in unresolved if stp._code_like(r.mention)})
        pending: dict[str, list[str]] = {}
        if idx_u is not None and unresolved:
            for r, r2 in zip(res, sy.resolve_note(f"{vault_rel}/{note}", text, idx_u, ms)):
                if r.status == sy.UNRESOLVED and r2.status != sy.UNRESOLVED:
                    files = sorted({c.path for c in r2.candidates if c.path not in idx.files and c.path not in idx.all_files})
                    if files:
                        pending[r.mention.raw] = files
        latest = st.latest(st.for_note(all_stamps, note))
        out.append(NoteCoverage(note, len(ms), anchored, dangling, len(unresolved) - len(dangling),
                                latest is not None and latest.note_hash == st.note_hash(text),
                                len(latest.bindings) if latest else 0, pending))
    return out


def _has_untracked_code(repo: Path) -> bool:
    from . import gitx
    try:
        out = gitx.run(repo, "ls-files", "--others", "--exclude-standard")
    except gitx.GitError:
        return False
    return any(sy.is_code(f) or f.endswith((".json", ".jsonc")) for f in out.splitlines())


def report(rows: list[NoteCoverage], as_json: bool = False) -> str:
    if as_json:
        return json.dumps([r.__dict__ | {"ratio": round(r.ratio, 2)} for r in rows], indent=1)
    lines = [f"{'note':52} {'ment':>5} {'anch':>5} {'cov':>5} {'dang':>5} {'stamp':>5}"]
    tm = ta = 0
    for r in rows:
        lines.append(f"{r.note[-52:]:52} {r.mentions:5} {r.anchored:5} {r.ratio:5.0%} {len(r.dangling):5} {'yes' if r.stamped else 'no':>5}")
        tm += r.mentions; ta += r.anchored
    lines.append(f"{'TOTAL':52} {tm:5} {ta:5} {ta / tm if tm else 0:5.0%}")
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
