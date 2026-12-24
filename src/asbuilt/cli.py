"""The asbuilt command line."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from . import mentions as mn
from . import names
from . import symbols as sy


def cmd_survey(args: argparse.Namespace) -> int:
    """Resolve every mention in every note of a vault; print per-note counts (M1 proof)."""
    repo = Path(args.repo).resolve()
    vault = repo / args.vault
    from . import gitx
    if args.ref == "HEAD" and not gitx.has_head(repo):  # a new repository: survey what is on disk
        print("no commits yet: surveying the working tree (including files not yet added)")
        idx = sy.index(repo, "WORKTREE", untracked=True)
    else:
        idx = sy.index(repo, args.ref)
    notes = sorted(p for p in vault.rglob("*.md") if not names.in_hidden(p.relative_to(vault)))
    total = Counter()
    rows = []
    for p in notes:
        text = p.read_text(encoding="utf-8")
        rel = str(p.relative_to(repo))
        ms = mn.mentions(text)
        res = sy.resolve_note(rel, text, idx, ms)
        c = Counter(r.status for r in res)
        c["mentions"] = len(ms)
        c["targets"] = len({t for r in res for t in r.targets})
        total.update(c)
        rows.append((rel, c, res))
        if args.verbose:
            for r in res:
                print(f"{rel}:{r.mention.line}\t{r.status}\t{r.mention.raw!r}\t{r.rule}\t{','.join(r.targets)}")
    print(f"{'ment':>5} {'res':>4} {'sup':>4} {'const':>5} {'unres':>5} {'targets':>7}  note")
    for rel, c, _ in rows:
        print(f"{c['mentions']:5} {c[sy.RESOLVED]:4} {c[sy.SUPERSET]:4} {c[sy.CONSTANT_ONLY]:5} {c[sy.UNRESOLVED]:5} {c['targets']:7}  {rel}")
    print(f"{total['mentions']:5} {total[sy.RESOLVED]:4} {total[sy.SUPERSET]:4} {total[sy.CONSTANT_ONLY]:5} {total[sy.UNRESOLVED]:5} {'':7}  TOTAL")
    print(f"symbols indexed: {len(idx.symbols)} in {len(idx.files)} files at {args.ref}")
    if args.json:
        Path(args.json).write_text(json.dumps(
            [{"note": rel, "counts": dict(c), "resolutions": [
                {"line": r.mention.line, "raw": r.mention.raw, "status": r.status, "rule": r.rule, "targets": r.targets}
                for r in res]} for rel, c, res in rows], indent=1))
    return 0


def cmd_stamp(args: argparse.Namespace) -> int:
    from . import drift_io, stamp as stp, stamps as st
    verdict = st.ACK if args.ack else None
    if args.all != (args.note is None):
        print("asbuilt stamp: name a note, or `--all` for every note that has no stamp yet", file=sys.stderr)
        return 2
    if args.all:
        return _stamp_all(args)
    try:
        stp.whole(args.repo)
        args.note = stp.find_note(args.repo, args.vault, args.note)
        r = stp.stamp(Path(args.repo), args.vault, args.note, by=args.by, verdict=verdict,
                      reason=args.reason or "", file_anchors=args.file_anchors)
    except (stp.StampError, st.Busy) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(f"stamped {args.note}: {r.linked} bindings, {len(r.stamp.unresolved)} unresolved mentions, verdict={r.stamp.verdict}")
    for line in stp.said(r):
        print(line, file=sys.stderr)
    return 0


def _stamp_all(args: argparse.Namespace) -> int:
    from . import drift_io, staged, stamp as stp, stamps as st
    repo = Path(args.repo)
    if args.ack or args.reason or args.file_anchors:
        print("asbuilt stamp: --all binds notes as they stand, so it takes no --ack, --reason or --file-anchors", file=sys.stderr)
        return 2
    try:
        rs = stp.stamp_all(repo, args.vault, by=args.by)
    except (stp.StampError, st.Busy, drift_io.DriftError) as e:
        print(f"asbuilt stamp: {e}", file=sys.stderr)
        return 2
    if not rs:
        print("every committed note has a stamp")
        return 0
    for line in [l for r in rs for l in stp.said(r)]:
        print(line, file=sys.stderr)
    staged.stage_records(repo, args.vault)
    bound = [r for r in rs if r.linked]
    print(f"bound {len(bound)} of {len(rs)} notes to the code they name, and staged the records: commit them. From then on, a commit that "
          "changes that code asks about the note.")
    gone = {d for r in rs for d in r.stamp.dangling}
    print("Nobody has checked these notes against the code: a stamp only says which code they were bound to."
          + (f" {len(gone)} name{'s' if len(gone) > 1 else ''} in them match{'' if len(gone) > 1 else 'es'} nothing in it: read those notes first "
             "(`asbuilt coverage` lists them)." if gone else ""))
    return 0


def _never_stamped(notes: list[str]) -> str:
    return (f"{len(notes)} note{'s were' if len(notes) > 1 else ' was'} committed without the gate, so nothing checks "
            f"{'them' if len(notes) > 1 else 'it'} yet: `asbuilt stamp --all` binds {'them' if len(notes) > 1 else 'it'}")


def cmd_ack(args: argparse.Namespace) -> int:
    from . import ack, affected as af, drift_io, stamp as stp, stamps as st
    try:
        return ack.run(Path(args.repo), args.vault, ack.groups(args.steps or []), by=args.by)
    except (ack.AckError, stp.StampError, st.Busy, af.CannotVerify, drift_io.DriftError) as e:
        print(f"asbuilt ack: {e}", file=sys.stderr)
        return 2


def cmd_rebind(args: argparse.Namespace) -> int:
    from . import affected as af, stamp as stp, stamps as st, __version__
    try:
        r = stp.rebind(Path(args.repo), args.vault, reason=args.reason or f"rebind: asbuilt {__version__} binding rules", by=args.by)
    except (stp.StampError, af.CannotVerify, st.Busy) as e:
        print(f"asbuilt rebind: {e}", file=sys.stderr)
        return 2
    print(f"rebound {len(r.done)} note{'' if len(r.done) == 1 else 's'}; {r.unchanged} already bind what they should"
          + (f"; {len(r.edited)} edited since their stamp, left for their commit: " + ", ".join(r.edited) if r.edited else ""))
    if r.changed:
        print(f"{len(r.changed)} left as they are, because code they name changed (or does not parse) and nobody has reconciled them "
              "(`asbuilt check <note>`): " + ", ".join(r.changed))
    if r.ambiguous:
        print(f"{sum(r.ambiguous.values())} names in {len(r.ambiguous)} notes are defined in several files, so nothing checks them; "
              "`asbuilt coverage` lists them, with what to write")
    if r.left:
        one, n = sum(r.left.values()) == 1, len(r.left)
        print(f"{sum(r.left.values())} word{'' if one else 's'} in {n} note{'' if n == 1 else 's'} {'is' if one else 'are'} also the name of code written "
              f"after the note, so nothing binds {'it' if one else 'them'}; `asbuilt coverage` says what to write if a note means that code")
    if r.turned:
        print("These names are bound to another file than before:\n  " + "\n  ".join(r.turned))
    for why, those in r.lost.items():
        print(f"Nothing checks these any more{why}:\n  " + "\n  ".join(those))
    if r.failed:
        print("drift could not bind these:\n  " + "\n  ".join(r.failed))
    if r.done:
        print(f"Then: git add drift.lock {st.stamps_rel(args.repo, args.vault)} && git commit")
    return 0


def cmd_compact(args: argparse.Namespace) -> int:
    from . import install, stamp as stp, stamps as st
    vault = Path(args.repo) / args.vault
    p = st.stamps_path(vault)
    size = p.stat().st_size if p.exists() else 0
    gone = [n for n in st.load(vault).notes() if not (vault / n).exists()]
    try:
        before, kept = stp.compact(args.repo, args.vault)
    except stp.StampError as e:
        print(f"asbuilt compact: {e}", file=sys.stderr)
        return 2
    install.install_attributes(names.folder(vault), install.Writer(Path(args.repo)))
    print(f"kept {kept} of {before} stamps ({size / 1e6:.1f} MB → {(p.stat().st_size if p.exists() else 0) / 1e6:.1f} MB); "
          "the dropped ones are superseded" + (", or their note is gone" if gone else "") + ", and stay in git history")
    if gone:
        print(f"no stamp is left for {len(gone)} note{'s that are' if len(gone) > 1 else ' that is'} gone: {', '.join(gone)}")
    print(f"Then: git add drift.lock {Path(st.stamps_rel(args.repo, args.vault)).parent} && git commit")
    return 0


def cmd_signatures(args: argparse.Namespace) -> int:
    from . import signatures
    try:
        cs = signatures.changes(Path(args.repo or _repo_default()), rev=args.rev)
    except Exception as e:  # an error is the only nonzero exit: findings are data, not failure
        print(f"asbuilt signatures: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(signatures.to_json(cs))
    else:
        for c in cs:
            print(f"{c.kind:9} {c.path}#{c.qualname}" + (f"\n  was: {c.was}" if c.was else "") + (f"\n  now: {c.now}" if c.now else ""))
        print(f"{len(cs)} exported API change(s)" + (f" in {args.rev}" if args.rev else " staged"))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from . import check as ck, render, staged, stamp as stp
    try:
        args.note = stp.find_note(args.repo, args.vault, args.note)
    except stp.StampError as e:
        print(f"asbuilt check: {e}", file=sys.stderr)
        return 2
    with staged.complete(Path(args.repo), args.vault) as root:
        rep = ck.check(root, args.vault, args.note, git_repo=args.repo)
    if args.json:
        print(json.dumps(rep.to_dict(), indent=1))
    else:
        print(render.render(rep))
    return 0 if rep.state == ck.FRESH else 1


def _repo_default() -> str:
    import subprocess
    p = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else "."


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--repo", default=None, help="repository root (default: the current git repo)")
    p.add_argument("--vault", default=None,
                   help="vault path relative to the repo (default: from .asbuilt/config.json)")


def _resolve(args: argparse.Namespace) -> None:
    """Fill --repo/--vault defaults: the current git root and the configured vault."""
    from . import config
    args.repo = args.repo or _repo_default()
    if not args.vault:
        args.vault = config.load(args.repo).get("vault")
        if not args.vault:
            raise SystemExit("asbuilt: which folder holds the notes? Nothing here says yet: `asbuilt init --vault <path>` sets it")
    args.vault = config.vault_path(args.repo, args.vault)
    if not getattr(args, "dry_run", False):
        names.take_cache(Path(args.repo) / args.vault)


def main_livedocs() -> int:
    """The command's old name. Scripts read `signatures` and hooks run `hook`, so those stay quiet."""
    if len(sys.argv) > 1 and sys.argv[1] not in ("hook", "signatures"):
        print("note: livedocs is now called asbuilt; this command keeps working under both names.", file=sys.stderr)
    return main()


def main(argv: list[str] | None = None) -> int:
    from . import __version__
    ap = argparse.ArgumentParser(prog="asbuilt")
    ap.add_argument("--version", action="version", version=f"asbuilt {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("brief", help="where the project stands, for an agent (or a person) starting work: status and its age, what changed "
                       "since, decisions, which notes to trust, what to read")
    _common(s)
    s.add_argument("about", nargs="*", help="the task's words, or paths: list the notes about them instead of the reading order")
    s.set_defaults(fn=cmd_brief)

    s = sub.add_parser("survey", help="resolve mentions across a vault and report counts")
    _common(s)
    s.add_argument("--ref", default="HEAD")
    s.add_argument("--json", help="write per-note resolutions here")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_survey)

    s = sub.add_parser("stamp", help="bind a note's code mentions with drift and record a stamp")
    _common(s)
    s.add_argument("note", nargs="?", help="the note's path, from the vault, the repository root or here")
    s.add_argument("--all", action="store_true", help="every committed note that has no stamp yet: a vault that was here before asbuilt")
    s.add_argument("--by", default="human")
    s.add_argument("--ack", action="store_true", help="re-verify without edits (requires --reason)")
    s.add_argument("--reason")
    s.add_argument("--file-anchors", action="store_true", help="also bind bare module mentions to whole files")
    s.set_defaults(fn=cmd_stamp)

    s = sub.add_parser("ack", usage="asbuilt ack [-h] [--repo REPO] [--vault VAULT] [--by BY] [NOTE ... -m WHY] ...",
                       help="say that notes are still right, and why; without notes: ack what can't have made one wrong, list the rest")
    _common(s)
    step = lambda kind: lambda value: (kind, value)
    s.add_argument("--note", dest="steps", action="append", type=step("note"), help=argparse.SUPPRESS)
    s.add_argument("-m", "--reason", dest="steps", action="append", type=step("why"), metavar="WHY",
                   help="why the notes named since the last -m are still right")
    s.add_argument("--by", default="human")
    s.set_defaults(fn=cmd_ack)

    s = sub.add_parser("rebind", help="re-stamp every unedited note under the current binding rules (after an upgrade)")
    _common(s)
    s.add_argument("--reason", help="recorded on each ack (default: 'rebind: asbuilt <version> binding rules')")
    s.add_argument("--by", default="human")
    s.set_defaults(fn=cmd_rebind)

    s = sub.add_parser("compact", help="keep only the stamps still in use (for a stamps file written before 0.2.3)")
    _common(s)
    s.set_defaults(fn=cmd_compact)

    s = sub.add_parser("signatures", help="exported API signatures changed, added or removed: staged (--cached) or in a commit (--rev)")
    s.add_argument("--repo", default=None, help="repository root (default: the current git repo)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--cached", action="store_true", help="the staged index against HEAD (the default)")
    g.add_argument("--rev", help="a commit against its first parent")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_signatures)

    s = sub.add_parser("check", help="report a note's freshness (read-only)")
    _common(s)
    s.add_argument("note")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("replay", help="1a harness: replay history, stamping and checking notes")
    _common(s)
    s.add_argument("--from", dest="start", required=True)
    s.add_argument("--to", dest="end", default="HEAD")
    s.add_argument("--out", required=True)
    s.add_argument("--limit", type=int)
    s.add_argument("--file-anchors", action="store_true")
    s.add_argument("--refine", action="store_true", help="suppress flags when mentioned members are unchanged (run-2 mode)")
    s.add_argument("--gate", action="store_true", help="simulate the pre-commit gate: ack what each commit flags (overhead runs)")
    s.set_defaults(fn=cmd_replay)

    s = sub.add_parser("affected", help="notes bound to files changed in the working tree (or --cached: the index)")
    _common(s)
    s.add_argument("--cached", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_affected)

    s = sub.add_parser("verify", help="CI: check every stamped note against the checked-out tree; exit 1 on changed/broken, 2 if it could not check")
    _common(s)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_verify)

    s = sub.add_parser("coverage", help="which of each note's code mentions are anchored; dangling names")
    _common(s)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_coverage)

    s = sub.add_parser("init", aliases=["install-hooks"],
                       help="set up the git gate (.githooks + core.hooksPath), .asbuilt/config.json, and the Claude Code Stop heads-up")
    _common(s)
    s.add_argument("--no-claude", action="store_true", help="skip the Claude Code adapter")
    s.add_argument("--shared", action="store_true", help="write .claude/settings.json (project) instead of settings.local.json")
    s.add_argument("--read-gate", action="store_true", help="also install the read-time gate (Tier 2, opt-in)")
    s.add_argument("--bypass-log", action="store_true", help="also log reads that bypass the gate (measurement only)")
    s.add_argument("--gate", choices=["commit", "branch"], help="ask at every commit (the default), or once per branch: "
                   "feature-branch commits only list the notes that wait, and CI's `asbuilt verify` stops the merge")
    s.add_argument("--no-agents-block", action="store_true", help="don't append the instruction block to AGENTS.md/CLAUDE.md")
    s.add_argument("--dry-run", action="store_true", help="list what would be written or set, and change nothing")
    s.set_defaults(fn=cmd_install)

    s = sub.add_parser("new-vault", help="scaffold an Obsidian vault for this project and wire asbuilt in (folders, Home, templates, gate, AGENTS.md)")
    s.add_argument("vault", help="vault path relative to the repo, e.g. docs/vault")
    s.add_argument("--repo", default=None)
    s.add_argument("--name", help="vault title (default: '<project> vault')")
    s.add_argument("--scaffold-modules", action="store_true", help="seed one empty note per source module under src/")
    s.add_argument("--dry-run", action="store_true", help="list what would be written or set, and change nothing")
    s.set_defaults(fn=cmd_new_vault)

    s = sub.add_parser("hook", help="hook entry points (called by git and by the harness adapters)")
    s.add_argument("name", choices=["pre-commit", "stop", "read-gate", "bypass-log"])
    s.set_defaults(fn=cmd_hook)

    s = sub.add_parser("grade", help="export grading items from a replay run, or summarise verdicts")
    s.add_argument("action", choices=["export", "pregrade", "reuse", "split", "summarize"])
    s.add_argument("--repo")
    s.add_argument("--vault")
    s.add_argument("--out", required=True, help="the replay output directory")
    s.add_argument("--batch-size", type=int, default=80)
    s.add_argument("--from-run", help="reuse: the earlier run directory to carry verdicts from")
    s.set_defaults(fn=cmd_grade)

    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["ack"]:
        from . import ack
        argv = ["ack", *ack.argv(argv[1:])]
    args = ap.parse_args(argv)
    from .config import ConfigError
    from .drift_io import DriftError
    from .stamps import Unreadable
    from .writer import SetupError
    try:
        if hasattr(args, "vault") and args.cmd != "new-vault":
            _resolve(args)
        return args.fn(args)
    except (ConfigError, DriftError, Unreadable, SetupError) as e:
        print(f"asbuilt: {e}", file=sys.stderr)
        return 2


def cmd_grade(args: argparse.Namespace) -> int:
    from . import grade
    if args.action == "export":
        if not (args.repo and args.vault):
            print("grade export needs --repo and --vault", file=sys.stderr)
            return 2
        grade.export(Path(args.repo), args.vault, args.out)
    elif args.action == "pregrade":
        grade.pregrade(args.out)
    elif args.action == "reuse":
        grade.reuse(args.from_run, args.out)
    elif args.action == "split":
        grade.split(args.out, args.batch_size)
    else:
        grade.summarize(args.out)
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    from . import replay
    summ = replay.run(Path(args.repo), args.vault, args.start, args.end, args.out, limit=args.limit,
                      file_anchors=args.file_anchors, refine=args.refine, gate=args.gate)
    print(json.dumps(summ.__dict__, indent=1))
    return 0


def cmd_affected(args: argparse.Namespace) -> int:
    from . import affected as af, render
    reports = af.affected(Path(args.repo), args.vault, cached=args.cached)
    if args.json:
        print(json.dumps([r.to_dict() for r in reports], indent=1))
    else:
        lines = af.summary_lines(reports)
        print("\n".join(lines) if lines else "no affected notes")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from . import affected as af, arrivals, check as ck, stamp as stp
    try:
        reports = af.verify(Path(args.repo), args.vault)
    except af.CannotVerify as e:
        print(f"asbuilt verify: nothing was checked: {e}", file=sys.stderr)
        return 2
    # The gate's rule: a change that can't have made the note wrong (comments, a move) is acked by the
    # next commit that touches the code, and is no reason for CI to fail.
    benign = [r for r in reports if ck.mechanically_benign(r)]
    bad = [r for r in reports if r.state in (ck.CHANGED, ck.BROKEN) and r not in benign]
    if args.json:
        late = af.unbound(Path(args.repo), args.vault, reports)
        never = [ck.Report(n, ck.UNKNOWN, ["never-stamped"]) for n in stp.unchecked(args.repo, args.vault)]
        print(json.dumps([r.to_dict() | {"waiting": late.get(r.note, [])} for r in [*reports, *never]], indent=1))
    else:
        counts = Counter(r.state for r in reports)
        print(f"asbuilt verify: {len(reports)} stamped note{'s' if len(reports) != 1 else ''}" + (" — " if counts else "") +
              ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) +
              (f" ({len(benign)} of the changed only in ways that can't make the note wrong)" if benign else ""))
        for line in af.summary_lines(bad):
            print("  " + line)
        if benign:
            print(f"  only in such ways: {', '.join(r.note for r in benign[:12])}" + (f" and {len(benign) - 12} more" if len(benign) > 12 else ""))
        if skipped := af.unparsed(reports):
            print("  " + skipped)
        texts = af.uncovered(args.repo, args.vault, reports)
        late = af.unbound(Path(args.repo), args.vault, reports)
        for line in af.unknown([r for r in reports if r.note not in texts and r.note not in late]):
            print("  " + line)
        if texts:
            print(f"  no stamp is about what {len(texts)} note{'s say' if len(texts) > 1 else ' says'} now, because a merge put the text together or it "
                  f"was committed past the gate. `asbuilt ack` stamps {'them' if len(texts) > 1 else 'it'}: {', '.join(texts)}")
        if late:
            print(f"  not checked yet: code that {len(late)} note{'s' if len(late) > 1 else ''} already named is here now, as after a merge. "
                  "`asbuilt ack` binds it: " + arrivals.line(late))
        if never := stp.unchecked(args.repo, args.vault):
            print(f"  {_never_stamped(never)}: {', '.join(never[:12])}" + (f" and {len(never) - 12} more" if len(never) > 12 else ""))
        if bad:
            print("Code that these notes name changed, and nobody has said whether they are still right. Read each one next to its code, "
                  "then edit it, or run `asbuilt ack`.")
    # A check that could not run must not pass: drift missing in CI read as success until 0.2.3.
    failed = next((x for r in reports for x in r.reasons if x.startswith(ck.CHECKER_ERROR)), None)
    if failed:
        print(f"asbuilt verify: nothing was checked ({failed.removeprefix(ck.CHECKER_ERROR + ': ')})", file=sys.stderr)
        return 2
    return 1 if bad else 0


def cmd_brief(args: argparse.Namespace) -> int:
    from . import affected as af, brief
    try:
        print(brief.brief(Path(args.repo), args.vault, args.about))
    except af.CannotVerify as e:
        print(f"asbuilt brief: {e}", file=sys.stderr)
        return 2
    return 0


def cmd_coverage(args: argparse.Namespace) -> int:
    from . import coverage as cov, staged
    with staged.complete(Path(args.repo), args.vault) as root:
        print(cov.report(cov.coverage(root, args.vault, args.repo), as_json=args.json))
    return 0


def _report(log: list[str], dry: bool) -> None:
    for line in log:
        print(("would " if dry else "") + line)
    if not log:
        print("nothing to change: already set up")


def cmd_install(args: argparse.Namespace) -> int:
    from . import install, stamp as stp, stamps as st, writer
    repo = Path(args.repo).resolve()
    if not (repo / args.vault).is_dir():  # the config would point at nothing, and the gate would check nothing
        raise writer.SetupError(f"there is no folder {args.vault} in {repo}. Name the folder your notes are in, "
                                f"or make a new vault: asbuilt new-vault {args.vault}")

    def steps(w: writer.Writer) -> None:
        install.install_config(repo, args.vault, w=w, gate=args.gate)
        install.install_git(repo, w)
        install.install_gitguardian(repo, args.vault, w=w)
        if not args.no_claude:
            install.install_claude(repo, shared=args.shared, read_gate=args.read_gate, bypass_log=args.bypass_log, w=w)
        if not args.no_agents_block and install.install_agents_block(repo, args.vault, w=w) is None:
            w.say("skip the agents block: no AGENTS.md or CLAUDE.md here (add one, then run this again)")

    _report(writer.carry_out(repo, steps, args.dry_run), args.dry_run)
    if args.dry_run:
        return 0
    if not install.check_drift():
        print("warning: `drift` is not on PATH. Install it: brew install fiberplane/tap/drift  (or curl -fsSL https://drift.fp.dev/install.sh | sh)")
    if msg := install.check_languages(repo):
        print(msg)
    p = st.stamps_path(repo / args.vault)
    if p.exists():
        print("existing stamps found: after an upgrade, run `asbuilt rebind` once and commit, so that notes nobody edits bind by the "
              "current rules too.")
        if p.stat().st_size > 1_000_000:
            print(f"{p.relative_to(repo)} is {p.stat().st_size / 1e6:.0f} MB, mostly superseded stamps: `asbuilt compact` drops them.")
    if never := stp.unchecked(repo, args.vault):
        print(_never_stamped(never) + ". Then commit.")
    from . import config
    if config.load(repo).get("gate") == "branch":
        print("\"gate\": \"branch\" lets commits on a branch through with notes left to reconcile, so CI has to stop the merge: "
              "run `asbuilt verify` in a job on pull requests, and make it required.")
    print("done. CI: run `asbuilt verify` in a job to catch --no-verify commits, merges and rebases.")
    return 0


def cmd_new_vault(args: argparse.Namespace) -> int:
    from . import install, scaffold
    from . import config
    repo = Path(args.repo or _repo_default()).resolve()
    args.vault = config.vault_path(repo, args.vault)
    _report(scaffold.new_vault(repo, args.vault, name=args.name, scaffold_modules=args.scaffold_modules,
                               dry=args.dry_run), args.dry_run)
    if args.dry_run:
        return 0
    if not install.check_drift():
        print("warning: `drift` is not on PATH. Install it: brew install fiberplane/tap/drift")
    if msg := install.check_languages(repo):
        print(msg)
    print(f"done. Open {repo / args.vault} in Obsidian (Open folder as vault). Commit, then write notes; each commit stamps them.")
    return 0


def cmd_hook(args: argparse.Namespace) -> int:
    mod = {"pre-commit": "pre_commit", "stop": "stop_heads_up", "read-gate": "read_gate", "bypass-log": "bypass_log"}[args.name]
    import importlib
    return importlib.import_module(f"asbuilt.hooks.{mod}").main()


if __name__ == "__main__":
    sys.exit(main())
