"""Grading for the 1a run: export items with all the context a grader needs, and summarise verdicts.

Item kinds
  episode        a (note, stamp, anchor) that was flagged non-fresh — grader asks: was the note actually wrong?
  at_risk        a fresh row where an anchored file changed in that commit — grader asks: did this commit make
                 the note wrong?  (a "yes" is a miss)
  pre_edit_fresh the author edited a note although its anchors read fresh — same question (candidate miss)

Verdicts (verdicts.jsonl): {"id": …, "verdict": "wrong" | "still-right", "cause": <tag>, "by": …}
Causes: real, class-granularity, formatter, comment-only, decorator, prose-only-claim, moved, ambiguous-superset,
        attribute-guess, file-anchor, other

    uv run python eval/grade.py export|pregrade|reuse|split|summarize --out results/<run> [--repo … --vault …]
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path

from asbuilt import astdiff, gitx, names, stamps as st

MAX_DIFF_LINES = 160
MAX_NOTE_LINES = 120
MAX_EXCERPT_CHARS = 12000  # notes with paragraph-long lines (gravity-works) would otherwise swamp a batch


def _replay_commits(repo: Path, branch: str) -> dict[int, str]:
    """seq → replay commit hash, from the branch's own commit messages."""
    out = gitx.run(repo, "log", "--reverse", "--format=%H %s", branch)
    m: dict[int, str] = {}
    for line in out.splitlines():
        h, _, msg = line.partition(" ")
        if msg.startswith("replay ") and "(seq " in msg:
            m[int(msg.rsplit("(seq ", 1)[1].rstrip(")"))] = h
    return m


def _note_excerpt(text: str, lines: list[int], ctx: int = 4) -> str:
    out = _note_excerpt_lines(text, lines, ctx)
    if len(out) > MAX_EXCERPT_CHARS:
        out = out[:MAX_EXCERPT_CHARS] + "\n   … (excerpt truncated; the full note is on the replay branch)"
    return out


def _note_excerpt_lines(text: str, lines: list[int], ctx: int = 4) -> str:
    ls = text.splitlines()
    if len(ls) <= MAX_NOTE_LINES and (not lines or len(text) <= MAX_EXCERPT_CHARS) or not lines:
        return "\n".join(f"{i:4}: {l}" for i, l in enumerate(ls[:MAX_NOTE_LINES], 1))
    keep: set[int] = set()
    for n in lines:
        keep.update(range(max(1, n - ctx), min(len(ls), n + ctx) + 1))
    out, last = [], 0
    for i in sorted(keep):
        if i != last + 1:
            out.append("   …")
        out.append(f"{i:4}: {ls[i - 1]}")
        last = i
    return "\n".join(out)


def _mention_lines(repo: Path, rc: str, vault_rel: str, stamp_id: str | None, paths: list[str]) -> list[int]:
    """Note lines whose mentions are bound to `paths`, from the stamp the row was checked against."""
    if not stamp_id:
        return []
    blob = next((b for d in (names.FOLDER, names.OLD_FOLDER)
                 if (b := gitx.blob_at(repo, rc, f"{vault_rel}/{d}/stamps.jsonl"))), "")
    stamped, _, h12 = stamp_id.partition("|")
    for line in blob.splitlines():
        if stamped in line and h12 in line:
            s = st.Stamp.from_json(line)
            if s.stamped == stamped and s.note_hash.startswith(h12):
                return sorted({ln for t, raws in s.mentions.items() if t.split("#", 1)[0] in paths for _, ln in raws})
    return []


def _diff(repo: Path, a: str, b: str, paths: list[str]) -> str:
    if not paths:
        return ""
    out = subprocess.run(["git", "-C", str(repo), "diff", "--stat=80", "-p", a, b, "--", *paths],
                         capture_output=True, text=True).stdout.splitlines()
    if len(out) > MAX_DIFF_LINES:
        out = out[:MAX_DIFF_LINES] + [f"… ({len(out) - MAX_DIFF_LINES} more lines)"]
    return "\n".join(out)


def export(repo: str | Path, vault_rel: str, out_dir: str | Path) -> Path:
    repo, out_dir = Path(repo).resolve(), Path(out_dir).resolve()
    meta = dict(l.split("=", 1) for l in (out_dir / "replay.txt").read_text().splitlines() if "=" in l)
    branch = meta["branch"]
    seqs = _replay_commits(repo, branch)
    rows = [json.loads(l) for l in (out_dir / "rows.jsonl").read_text().splitlines()]
    episodes = [json.loads(l) for l in (out_dir / "episodes.jsonl").read_text().splitlines()]
    items: list[dict] = []

    def note_at(seq: int, note: str, pre: bool = False) -> str:
        rc = seqs[seq - 1] if pre else seqs[seq]
        return gitx.blob_at(repo, rc, f"{vault_rel}/{note}") or ""

    for e in episodes:
        seq = e["first_seq"]
        rc = seqs[seq]
        lines = sorted({n for f in e["findings"] for n in f["note_lines"]})
        findings = []
        for f in e["findings"]:
            was = now = None
            path, _, top = f["target"].partition("#")
            if f["base_commit"] and f["qualname"]:
                was = astdiff.symbol_source(gitx.blob_at(repo, f["base_commit"], path) or "", f["qualname"], path=path)
                now = astdiff.symbol_source(gitx.blob_at(repo, rc, path) or "", f["qualname"], path=path)
            findings.append({"target": f["target"], "qualname": f["qualname"], "kind": f["kind"], "detail": f["detail"],
                             "was": was, "now": now, "note_lines": f["note_lines"]})
        items.append({"id": f"ep:{e['note']}|{e['stamp_id']}|{e['target']}", "kind": "episode", "note": e["note"],
                      "seq": seq, "commit": e["first_commit"][:8], "state": e["state"], "reasons": e["reasons"],
                      "findings": findings, "note_excerpt": _note_excerpt(note_at(seq, e["note"]), lines),
                      "question": "Given the code change, is any claim in this note now wrong?"})

    for r in rows:
        if r["at_risk"] or (r["phase"] == "pre_edit" and r["state"] == "fresh" and r["bound_paths_changed"]):
            kind = "at_risk" if r["at_risk"] else "pre_edit_fresh"
            seq = r["seq"]
            text = note_at(seq, r["note"], pre=(r["phase"] == "pre_edit"))
            lines = _mention_lines(repo, seqs[seq], vault_rel, r["stamp_id"], r["bound_paths_changed"])
            items.append({"id": f"{kind}:{r['note']}|{r['commit'][:8]}", "kind": kind, "note": r["note"], "seq": seq,
                          "commit": r["commit"][:8], "state": r["state"], "changed_paths": r["bound_paths_changed"],
                          "code_diff": _diff(repo, seqs[seq - 1], seqs[seq], r["bound_paths_changed"]),
                          "note_excerpt": _note_excerpt(text, lines, ctx=2),
                          "question": "These anchored files changed but the note read FRESH. Did the change make any claim in the note wrong?"})

    (out_dir / "items.jsonl").write_text("\n".join(json.dumps(i, separators=(",", ":")) for i in items) + "\n")
    counts = Counter(i["kind"] for i in items)
    print(f"exported {len(items)} items: {dict(counts)} → {out_dir / 'items.jsonl'}")
    return out_dir / "items.jsonl"


def _finding_mix(e: dict) -> str:
    ks = {f["kind"] for f in e["findings"]}
    if ks <= {astdiff.UNCHANGED}:
        return "all-unchanged"
    if ks <= {astdiff.UNCHANGED, astdiff.COMMENT_ONLY}:
        return "comment-only"
    return "needs-reader"


def pregrade(out_dir: str | Path) -> int:
    """Mechanical verdicts: episodes where nothing the note mentioned changed are false flags by construction."""
    out_dir = Path(out_dir)
    items = [json.loads(l) for l in (out_dir / "items.jsonl").read_text().splitlines()]
    (out_dir / "verdicts").mkdir(exist_ok=True)
    n = 0
    with (out_dir / "verdicts" / "auto.jsonl").open("w") as f:
        for i in items:
            if i["kind"] != "episode":
                continue
            mix = _finding_mix(i)
            ks = {f["kind"] for f in i["findings"]}
            if mix == "all-unchanged":
                f.write(json.dumps({"id": i["id"], "verdict": "still-right", "cause": "class-granularity", "by": "auto"}) + "\n"); n += 1
            elif mix == "comment-only":
                f.write(json.dumps({"id": i["id"], "verdict": "still-right", "cause": "comment-only", "by": "auto"}) + "\n"); n += 1
            elif ks <= {"moved", astdiff.UNCHANGED}:  # verified pure move: mentioned members hash identically elsewhere
                f.write(json.dumps({"id": i["id"], "verdict": "still-right", "cause": "moved", "by": "auto"}) + "\n"); n += 1
    print(f"pregraded {n} episodes mechanically → {out_dir / 'verdicts' / 'auto.jsonl'}")
    return n


def split(out_dir: str | Path, batch_size: int = 80) -> list[Path]:
    """Write the items that need a reader into batch files (markdown, one item per section)."""
    out_dir = Path(out_dir)
    items = [json.loads(l) for l in (out_dir / "items.jsonl").read_text().splitlines()]
    auto = set()
    p = out_dir / "verdicts" / "auto.jsonl"
    if p.exists():
        auto = {json.loads(l)["id"] for l in p.read_text().splitlines() if l.strip()}
    p = out_dir / "verdicts" / "reused.jsonl"
    if p.exists():
        auto |= {json.loads(l)["id"] for l in p.read_text().splitlines() if l.strip()}
    todo = [i for i in items if i["id"] not in auto]
    bdir = out_dir / "batches"
    bdir.mkdir(exist_ok=True)
    paths = []
    for b in range(0, len(todo), batch_size):
        path = bdir / f"batch-{b // batch_size:02d}.md"
        with path.open("w") as f:
            for i in todo[b:b + batch_size]:
                _write_item_md(f, i)
        paths.append(path)
    print(f"{len(todo)} items need a reader → {len(paths)} batches of ≤{batch_size} in {bdir}")
    return paths


def _write_item_md(f, i: dict) -> None:
    f.write(f"\n---\n## {i['id']}\n**{i['kind']}** · note `{i['note']}` · seq {i['seq']} · commit {i['commit']} · state {i['state']}\n\n")
    f.write(f"**Q:** {i['question']}\n\n")
    for fd in i.get("findings", []):
        f.write(f"- `{fd['target']}` {fd['qualname']} — **{fd['kind']}** {fd['detail']} (note lines {fd['note_lines']})\n")
        was, now = (fd.get("was") or "").strip(), (fd.get("now") or "").strip()
        if was or now:
            if was and now and was != now:
                import difflib
                d = list(difflib.unified_diff(was.splitlines(), now.splitlines(), "was", "now", lineterm="", n=2))
                if len(d) > 80:
                    d = d[:80] + [f"… ({len(d) - 80} more lines)"]
                f.write("  ```diff\n  " + "\n  ".join(d) + "\n  ```\n")
            else:
                f.write(f"  ```\n  was: {was[:600]}\n  ---\n  now: {now[:600]}\n  ```\n")
    if i.get("code_diff"):
        f.write(f"\n```diff\n{i['code_diff']}\n```\n")
    f.write(f"\n<details><summary>note</summary>\n\n```\n{i['note_excerpt']}\n```\n</details>\n")


def _reuse_key(i: dict) -> tuple:
    """What makes two items across runs 'the same question': same note text, commit and target."""
    if i["kind"] == "episode":
        parts = i["id"][3:].split("|")  # note | stamped | hash12 | target
        return ("episode", parts[0], parts[2], i["commit"], "|".join(parts[3:]))
    return (i["kind"], i["note"], i["commit"])


def reuse(old_dir: str | Path, new_dir: str | Path) -> int:
    """Carry verdicts over from an earlier run for items that pose the same question."""
    old_dir, new_dir = Path(old_dir), Path(new_dir)
    old_items = {json.loads(l)["id"]: json.loads(l) for l in (old_dir / "items.jsonl").read_text().splitlines()}
    old_v = {v["id"]: v for v in _load_verdicts(old_dir) if v.get("by") != "auto"}
    by_key = {_reuse_key(old_items[i]): v for i, v in old_v.items() if i in old_items}
    n = 0
    (new_dir / "verdicts").mkdir(exist_ok=True)
    with (new_dir / "verdicts" / "reused.jsonl").open("w") as f:
        for l in (new_dir / "items.jsonl").read_text().splitlines():
            it = json.loads(l)
            v = by_key.get(_reuse_key(it))
            if v:
                f.write(json.dumps(v | {"id": it["id"], "reused_from": str(old_dir)}) + "\n"); n += 1
    print(f"reused {n} verdicts from {old_dir}")
    return n


def _load_verdicts(out_dir: Path) -> list[dict]:
    files = sorted((out_dir / "verdicts").glob("*.jsonl")) if (out_dir / "verdicts").exists() else []
    if (out_dir / "verdicts.jsonl").exists():
        files.append(out_dir / "verdicts.jsonl")
    vs: dict[str, dict] = {}
    rank = {"auto": 0, "agent": 1, "user": 2}
    for p in files:
        for l in p.read_text().splitlines():
            if not l.strip():
                continue
            v = json.loads(l)
            if v["id"] not in vs or rank.get(v.get("by", "agent"), 1) >= rank.get(vs[v["id"]].get("by", "agent"), 1):
                vs[v["id"]] = v
    return list(vs.values())


def summarize(out_dir: str | Path, exclude_prose_only: bool = True) -> dict:
    out_dir = Path(out_dir)
    items = {json.loads(l)["id"]: json.loads(l) for l in (out_dir / "items.jsonl").read_text().splitlines()}
    verdicts = _load_verdicts(out_dir)
    hits = false_flags = misses = at_risk_ok = prose_only = 0
    note_wrong_flagged = note_wrong_known = 0  # note-level precision among episodes with a note_wrong field
    reader_hits = reader_false = 0  # the same, excluding mechanical (auto) verdicts
    causes: Counter = Counter()
    by: Counter = Counter()
    for v in verdicts:
        it = items.get(v["id"])
        if not it:
            continue
        by[v.get("by", "agent")] += 1
        causes[(it["kind"], v["verdict"], v.get("cause", ""))] += 1
        if it["kind"] == "episode":
            if v["verdict"] == "wrong":
                hits += 1
                reader_hits += v.get("by") != "auto"
            else:
                false_flags += 1
                reader_false += v.get("by") != "auto"
            if "note_wrong" in v:
                note_wrong_known += 1
                note_wrong_flagged += bool(v["note_wrong"])
        else:
            if v["verdict"] == "wrong":
                if v.get("cause") == "prose-only-claim":
                    prose_only += 1
                    if exclude_prose_only:
                        continue
                misses += 1
            else:
                at_risk_ok += 1
    r3 = lambda x: round(x, 3) if x is not None else None
    precision = hits / (hits + false_flags) if hits + false_flags else None
    reader_precision = reader_hits / (reader_hits + reader_false) if reader_hits + reader_false else None
    miss_rate = misses / (misses + hits) if misses + hits else None
    res = {"graded": len(verdicts), "graded_by": dict(by),
           "episodes_wrong(hits)": hits, "episodes_still_right(false_flags)": false_flags,
           "unflagged_wrong(misses)": misses, "unflagged_ok": at_risk_ok, "misses_prose_only(excluded)": prose_only,
           "flag_precision_all": r3(precision), "flag_precision_reader_graded": r3(reader_precision),
           "note_level_precision(note_wrong among reader-graded episodes)": r3(note_wrong_flagged / note_wrong_known) if note_wrong_known else None,
           "miss_rate": r3(miss_rate),
           "causes": {f"{k[0]}/{k[1]}/{k[2]}": n for k, n in causes.most_common()}}
    print(json.dumps(res, indent=1))
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="Export grading items from a replay run, or summarise the verdicts.")
    ap.add_argument("action", choices=["export", "pregrade", "reuse", "split", "summarize"])
    ap.add_argument("--repo")
    ap.add_argument("--vault")
    ap.add_argument("--out", required=True, help="the replay's output directory")
    ap.add_argument("--batch-size", type=int, default=80)
    ap.add_argument("--from-run", help="reuse: the earlier run's directory, to carry verdicts from")
    args = ap.parse_args()
    if args.action == "export":
        if not (args.repo and args.vault):
            ap.error("export needs --repo and --vault")
        export(Path(args.repo), args.vault, args.out)
    elif args.action == "pregrade":
        pregrade(args.out)
    elif args.action == "reuse":
        if not args.from_run:
            ap.error("reuse needs --from-run")
        reuse(args.from_run, args.out)
    elif args.action == "split":
        split(args.out, args.batch_size)
    else:
        summarize(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
