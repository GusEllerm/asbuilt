"""`asbuilt brief`: what a fresh agent needs before it starts, in about 2,000 tokens (P47).

Agents told to "get up to speed" spent 18 to 23 calls and 50,000 to 70,000 tokens rebuilding the same
picture: the home note, the git log, the newest session log, the end of the decision log. This prints that
picture, says how old each part is, and names the few notes worth reading in full.

It needs no setup. It reads what vaults already have: a home note (`Home.md`, `Start Here.md`) with a status
and a reading order, a decision log, a folder of session logs. What a vault lacks is left out, and so is what
a shallow clone can't know. Everything quoted is the notes' own text, newest first by the dates it carries or
by `git blame`, because a status that nobody updated reads as well as one that is right.

The hook for a new session (`hooks.session_start`) has room for 10,000 characters and little time. `Brief.render` can be told both.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import math
import os
import re
import shlex
import subprocess
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import Future, wait
from pathlib import Path
from typing import NamedTuple

from . import audit as au, checker as ck, drift_io, gitx, staged, stamps as st, vault as vt
from .checker import ReportDisposition as Is
from .config import MemoryConfig, dated_by
from .vault import Ages, Item, Note, SectionHit, cut, day_of, plain
from .workspace import RecordStore, Workspace

MANY_ACKS = 5  # rare (7 notes of 572 in five vaults), and what a fresh reader of one found out of date
DAY = 86400

# Headings that say how to run a project and nothing else: "Run it", "Build and test", "Development".
_RUNNING = frozenset("run running build building test tests testing setup develop developing development".split())
_FILLER = frozenset("and check checking checks commands how it local locally project set the this to up".split())

TRIMMED = "(trimmed to fit hook limit; run `asbuilt brief` for the full view)"
# What gives way first where there is little room, by the keys of `Brief.say`, each down to so many lines. If that isn't enough, whole
# sections go, in the same order. How things are in this checkout and which notes to trust aren't in it: nothing else says those.
_GIVES_WAY = (("read", 3), ("decisions", 2), ("since", 1), ("session", 1), ("status", 3))

_ENDS, _AROUND = ".,;:?!", "`'\"*"  # what stands behind a word in a sentence, and on both sides of it
_CLOSED_BY = {"(": ")", "[": "]", ")": "(", "]": "["}  # also from the end


def _bare(word: str) -> str:
    """A name without what stands around it. It has no brackets of its own."""
    return word.lstrip(_AROUND + "()[]").rstrip(_AROUND + "()[]" + _ENDS)


def _peeled(word: str) -> Iterator[str]:
    """A path as it is written, and then with one mark less around it each time. A bracket that the path closes itself, as `app/(shop)` does,
    is part of it; one around all of it is not."""
    while word:
        yield word
        if word[-1] in _ENDS + _AROUND or word[-1] in ")]" and not _its_own(word[::-1]):
            word = word[:-1]
        elif word[0] in _AROUND or word[0] in "([" and not _its_own(word):
            word = word[1:]
        else:
            return


def _its_own(word: str) -> bool:
    """Whether the bracket that a word begins with is closed before its end."""
    depth = 0
    for i, c in enumerate(word):
        depth += (c == word[0]) - (c == _CLOSED_BY[word[0]])
        if not depth:
            return i < len(word) - 1
    return False


class Part(NamedTuple):
    """A section of a brief."""
    key: str
    heading: str  # "" for the top, which has its own
    lines: list[str]


def _text(parts: Iterable[Part], *end: str) -> str:
    return "\n".join([l for p in parts for l in ([f"## {p.heading}"] if p.heading else []) + p.lines + [""]] + [*end])


def _size(text: str) -> int:
    """As Claude Code counts it, in JavaScript: a character beyond the first 65,536, such as an emoji, is two."""
    return len(text) + sum(c > "\uffff" for c in text)


def _start(text: str, room: int) -> str:
    if room <= 0:
        return ""
    return text.encode("utf-16-le", "replace")[:2 * room].decode("utf-16-le", "ignore")  # without half a character at the end


def _fitted(parts: list[Part], end: str, room: int) -> str:
    """The brief in at most `room` characters, whatever is in the vault, and with a last line that says so if something had to go."""
    if _size(whole := _text(parts, end)) <= room:
        return whole
    longest = room // 4  # so that no one line costs all the others their place
    parts = [p._replace(lines=[l if _size(l) <= longest else f"{_start(l, longest - 2)} …" for l in p.lines]) for p in parts]
    fits: Callable[[], bool] = lambda: _size(_text(parts, end, TRIMMED)) <= room
    for key, least in _GIVES_WAY:
        for p in (p for p in parts if p.key == key):
            while len(p.lines) > least and not fits():
                p.lines.pop()
    for key, _ in _GIVES_WAY:
        if not fits():
            parts = [p for p in parts if p.key != key]
    if fits():
        return _text(parts, end, TRIMMED)
    # As many lines as there is room for, or the start of the first one.
    left = room - _size(TRIMMED) - 1
    kept: list[str] = []
    for line in _text(parts).split("\n"):
        if _size("\n".join([*kept, line])) > left:
            break
        kept.append(line)
    shown = "\n".join(kept).rstrip("\n") or _start(_text(parts), left)
    return _start(f"{shown}\n{TRIMMED}" if shown else TRIMMED, room)


def _ago(ts: float, now: float) -> str:
    d = int((now - ts) // DAY)
    return "today" if d < 1 else "yesterday" if d == 1 else f"{d} days ago"


def _n(count: int | str, thing: str) -> str:
    return f"{count} {thing}" if str(count) == "1" else f"{count} {thing}s"


def blame(repo: Path, path: str, shallow: bool = False) -> Ages:
    """Line → (when it was written, by which commit). An uncommitted line has no commit. A shallow clone's
    oldest commit takes the blame for all that came before it, so what it is blamed for is left out."""
    p = subprocess.run(["git", "-C", str(repo), "blame", "-p", "--", path], capture_output=True, text=True, errors="replace", timeout=60)
    out: Ages = {}
    when: dict[str, float] = {}
    cut_off: set[str] = set()
    sha, line = "", 0
    for l in p.stdout.split("\n"):
        if m := re.match(r"([0-9a-f]{40,64}) \d+ (\d+)", l):
            sha, line = m[1], int(m[2])
        elif l.startswith("author-time "):  # not the committer's: a rebase writes nothing
            when[sha] = float(l.split()[1])
        elif l == "boundary" and shallow:
            cut_off.add(sha)
        elif l.startswith("\t") and sha not in cut_off:
            out[line] = (when.get(sha, 0.0), "" if set(sha) == {"0"} else sha)
    return out


def _aside[T](work: Callable[[], T]) -> Future[T]:
    """Do it in a thread of its own. Python waits for the threads of an executor before it ends, also after `shutdown(wait=False)`, so
    that a command which failed here hung until drift was done. This thread ends with the command."""
    done: Future[T] = Future()

    def run() -> None:
        try:
            done.set_result(work())
        except BaseException as e:
            done.set_exception(e)
    threading.Thread(target=run, daemon=True).start()
    return done


class Brief:
    def __init__(self, repo: Path, vault_rel: str, about: list[str] | None = None, now: float | None = None):
        self.repo, self.vault_rel, self.about = Path(repo), vault_rel, about or []
        self.ws = Workspace.at(self.repo, vault_rel)
        self.now = now or dt.datetime.now().timestamp()
        self.vault = vt.Vault.load(self.ws.vault, self.ws.config.memory)
        self.notes, self.home = self.vault.notes, self.vault.home
        self.status_day = ""  # when the status was written, once known
        self.changed: dict[str, str] = {}  # notes whose code changed, with the state that the check gives them
        self.bindings: list[tuple[str, str]] = []  # (note, code) for each, once the audit has read them (`bind`)
        self.lock: Mapping[tuple[str, str], str] = {}  # drift.lock as the audit has read it, there before the audit is done
        self.parts: list[Part] = []

    def git(self, *args: str) -> list[str]:
        return [l for l in gitx.run(self.repo, *args, check=False).split("\n") if l]

    def log(self, *args: str) -> list[str]:
        """`git log`, without a shallow clone's oldest commit: that one seems to have added everything."""
        return ["-c", "core.quotePath=false", "log", *(["--min-parents=1"] if self.shallow else []), *args]

    @functools.cached_property
    def shallow(self) -> bool:
        return self.git("rev-parse", "--is-shallow-repository") == ["true"]

    def bind(self, lock: Iterable[tuple[str, str]]) -> None:
        """Take the bindings of this vault's notes, (note, code), out of drift.lock."""
        prefix = f"{self.vault_rel}/"
        self.bindings = [(self.named(doc.removeprefix(prefix)), target) for doc, target in lock if doc.startswith(prefix)]

    @functools.cached_property
    def _spelled(self) -> dict[str, str]:
        return {vt.path(rel): rel for rel in self.notes}

    def named(self, note: str) -> str:
        """What the vault calls a note that git or a record names. A Mac can have `é` as two characters on the disk where they have
        it as one, and such a note was taken for one that nothing checks."""
        return note if note in self.notes else self._spelled.get(vt.path(note), note)

    def path(self, note: Note | str) -> str:
        return f"{self.vault_rel}/{note.rel if isinstance(note, Note) else note}"

    def say(self, key: str, heading: str, lines: list[str]) -> None:
        if lines:
            self.parts.append(Part(key, heading, lines))

    # --- the parts

    def checkout(self) -> None:
        branch = "".join(self.git("symbolic-ref", "--short", "-q", "HEAD")) or "no branch (detached HEAD)"
        dirty = gitx.changed_files(self.repo) + gitx.paths(self.repo, "ls-files", "--others", "--exclude-standard")
        lines = [f"- On `{branch}`" + (f", {_n(len(dirty), 'file')} uncommitted: " + cut(", ".join(dirty[:6]), 220) if dirty
                                       else ", nothing uncommitted") + "."]
        if self.shallow:
            lines.append("- This is a shallow clone, so dates and later commits are left out where its history doesn't reach. "
                         "`git fetch --unshallow` gets the rest.")
        counts = "".join(self.git("rev-list", "--left-right", "--count", "@{upstream}...HEAD")).split()
        if len(counts) == 2 and counts != ["0", "0"] and self.git("merge-base", "@{upstream}", "HEAD"):
            lines.append(f"- {_n(counts[1], 'commit')} not pushed, {counts[0]} on the remote not here (as of the last fetch).")
        main = gitx.default_branches(self.repo)
        base = next((b for m in sorted(main) for b in (f"origin/{m}", m) if self.git("rev-parse", "-q", "--verify", b)), None)
        if branch not in main and base and self.git("merge-base", base, "HEAD"):
            if (ahead := "".join(self.git("rev-list", "--count", f"{base}..HEAD"))) != "0":
                lines.append(f"- This branch is {_n(ahead, 'commit')} ahead of `{base}`.")
        lines += [f"- config.json says that `{key}` is `{path}`, and the vault has no note there." for key, path in self.vault.missing.items()]
        lines += [f"- `snapshot_globs` in config.json has `{glob}`, which makes {what}, `{rel}`, a dated record, so nothing checks what it says."
                  for what, rel, glob in self.unwatched()]
        self.say("checkout", "This checkout", lines + self.elsewhere())

    def unwatched(self) -> list[tuple[str, str, str]]:
        """The home note and the decision log, if a pattern for other notes leaves them unchecked: `new-vault` refuses such places, and
        nothing did after an edit of config.json. A home note counts if it is one by the settings or by its name, and not if it is only
        the first with a status. A decision log is often a dated record because somebody wants that, so it counts only where `memory`
        names it, and what a note says of itself never does."""
        home = self.home if self.home and vt.is_home(self.home.rel, self.vault.memory) else None
        log = self.vault.decision_log if self.vault.memory.decision_log else None
        return [(what, n.rel, glob) for what, n in (("the home note", home), ("the decision log", log))
                if n and (glob := dated_by(n.rel, self.ws.config))]

    def elsewhere(self) -> list[str]:
        """The branches with recent work that isn't here."""
        out: list[str] = []
        seen: set[str] = set()
        tree = self.git("rev-parse", "HEAD^{tree}")
        for ref in self.git("for-each-ref", "--no-merged", "HEAD", "--sort=-committerdate", "--count=12",
                            "--format=%(refname:short)%09%(committerdate:unix)%09%(objectname)%09%(symref)", "refs/heads", "refs/remotes"):
            name, when, sha, points_to = ref.split("\t")
            if points_to or sha in seen or self.now - float(when) > 21 * DAY or len(out) == 4 or not self.git("merge-base", "HEAD", sha):
                continue
            seen.add(sha)
            if self.git("merge-tree", "--write-tree", "HEAD", sha) == tree:
                continue  # merging it would change nothing: it was squashed
            logs = [n for n in gitx.paths(self.repo, "diff", "--name-only", "--diff-filter=A", f"HEAD...{sha}", "--", self.vault_rel)
                    if vt.is_session_log(n.removeprefix(f"{self.vault_rel}/"), self.vault.memory)]
            out.append(f"- Not merged here: `{name}`, {_n(len(self.git('rev-list', f'HEAD..{sha}')), 'commit')}, last {_ago(float(when), self.now)}"
                       + (f"; its session log: `git show {shlex.quote(f'{name}:{logs[-1]}')}`" if logs else ""))
        return out

    def status(self) -> None:
        if not self.home:
            return
        s = vt.find(self.home.text, vt.STATUS)
        if s is None:
            self.say("since", "Latest commits", self.commits("-6")[:6])
            return
        ages = blame(self.repo, self.path(self.home), self.shallow)
        written = Item(s.start + 1, s.end, "").written(ages)
        code: list[str] = []
        if written and written[1]:
            when, code = f"written {day_of(written[0])}, {_ago(written[0], self.now)}", self.since(written[1])
        elif written:
            when = "edited, not committed"
        elif self.git("ls-tree", "HEAD", "--", self.path(self.home)):
            when, code = "age unknown", self.commits("HEAD")  # older than all that this clone knows about
        else:
            when = "not committed"
        self.status_day = day_of(written[0]) if written else ""
        count = ("" if written else "at least ") + _n(len(code), "commit")
        lines = [f"- **It may be out of date: {count} to the code came after it.**"] if code else []
        shown, left = vt.entries(s, ages)
        lines += [f"- {text}" for text in shown] + ([f"- ({left} more in the note)"] if left else [])
        self.say("status", f"Status, from {self.path(self.home)} ({when})", lines)
        if code or written and written[1]:
            self.say("since", f"Since that status: {count} to the code" if code else "Since that status",
                     code[:8] + ([f"- … and {len(code) - 8} more"] if len(code) > 8 else []) or ["- No commit has changed anything but notes."])

    def since(self, sha: str, tip: str = "HEAD") -> list[str]:
        """The commits to the code that what was written in `sha` doesn't know about. If a merge brought it
        here, the merge isn't one of them: they are what followed the merge, what the main line had that the
        branch hadn't, and what the branch did afterwards."""
        merges = {*self.git("rev-list", "--ancestry-path", "--merges", f"{sha}..{tip}")}
        merge = next((c for c in reversed(self.git("rev-list", "--first-parent", f"{sha}..{tip}")) if c in merges), None)
        if merge and self.git("rev-list", "-1", sha, f"^{merge}^1"):
            return self.commits(f"{merge}..{tip}") + self.commits(f"{sha}..{merge}^1") + self.since(sha, f"{merge}^2")
        return self.commits(f"{sha}..{tip}")

    def commits(self, which: str) -> list[str]:
        """Commits to anything but the notes, newest first; a merged pull request by its title, which GitHub
        puts in the merge commit's body."""
        raw = gitx.run(self.repo, *self.log("--first-parent", "--format=%h%x1f%cs%x1f%s%x1f%b%x1e", which, "--", ".",
                       f":(exclude){self.vault_rel}", ":(exclude)drift.lock"), check=False)
        out = []
        for entry in raw.split("\x1e"):
            sha, day, subject, body = (entry.strip("\n").split("\x1f") + [""] * 4)[:4]
            if m := re.match(r"Merge pull request (#\d+)", subject):
                subject = (body.strip().split("\n")[0] or subject) + f" ({m[1]})"
            if sha:
                out.append(f"- {sha} {day} {cut(subject, 120)}")
        return out

    def session(self) -> None:
        prefix = f"{self.vault_rel}/"
        added = {self.named(p.removeprefix(prefix)): self.now for p in gitx.paths(self.repo, "ls-files", "--others", "--exclude-standard", "--", self.vault_rel)}
        added |= {self.named(p.removeprefix(prefix)): self.now for p, how in gitx.staged_status(self.repo).items() if how == "A"}
        when = 0.0
        for l in self.git(*self.log("--diff-filter=A", "--no-renames", "--name-only", "--format=@%at", "--", self.vault_rel)):
            if l.startswith("@"):
                when = float(l[1:])
            else:
                added.setdefault(self.named(l.removeprefix(prefix)), when)
        day = {n.rel: d[0] if d else day_of(added[n.rel]) for n in self.vault.session_logs if (d := vt.DATE.search(Path(n.rel).name)) or n.rel in added}
        if not day:
            return
        rel = max(day, key=lambda r: (day[r], added.get(r, 0.0)))
        note = self.notes[rel]
        lines = [f"- {cut(note.opening, 400)}"] if note.opening else []
        for s in vt.find_all(note.text, vt.NEXT)[-1:]:
            lines += [f"- {s.title}: {cut(plain(i.text), 240)}" for i in vt.items(s.lines, 0)[:5]]
        self.say("session", f"Newest session log: {self.path(rel)} ({day[rel]}, ~{note.tokens:,} tokens)", lines or ["- (no summary)"])

    def decisions(self) -> None:
        log = self.vault.decision_log
        if log is None:
            return
        made, waiting = vt.decisions(log.text, functools.cache(lambda: blame(self.repo, self.path(log), self.shallow)))
        out = [f"- {day}: {cut(text, 230)}" for k, (day, text) in enumerate(made[:6]) if k < 3 or self.status_day and day > self.status_day]
        out += [f"- {w.title}: {w.total}." + (f" Latest: {w.latest[0]} — {cut(w.latest[1], 200)}" if w.latest else "") for w in waiting[:2]]
        self.say("decisions", f"Newest decisions, from {self.path(log)}" + (f" (~{log.tokens:,} tokens: search it, don't read it through)" if log.tokens > 8000 else ""), out)

    def audit(self, ws: Workspace, until: float | None = None, late: str = "") -> tuple[au.VaultAudit | str, Mapping[tuple[str, str], str]]:
        """What the check says of the vault, or why it couldn't run; and drift.lock as the check has read it, empty if it can't be read.
        It runs beside the rest, so it has a store of its own. `late`: why, if it is past `until`: drift is stopped then, and what the
        check says without its answers may be wrong."""
        records = RecordStore(ws)
        try:
            lock = self.lock = records.lock
        except drift_io.DriftError as e:
            return str(e), {}
        try:
            with drift_io.until(until):
                audit = au.audit_vault(records, include_unchecked=True, include_ack_counts=True)
            return late if until is not None and time.monotonic() >= until else audit.failed or audit, lock
        except (au.CannotVerify, drift_io.DriftError, st.Unreadable) as e:
            return str(e), lock

    def trust(self, audit: au.VaultAudit | str) -> None:
        if isinstance(audit, str):
            self.say("trust", "Which notes to trust", [f"- Not checked: {audit}. Treat what notes say about code as unverified."])
            return
        bad = audit.actionable
        self.changed = {self.named(r.note): r.state for r in bad}
        said = {self.named(note): kind for note, kind in audit.dispositions.items()}
        # Each note has one of these, and each of these is said, or a note that nothing checks would look like one that is checked.
        kinds = {n.rel: Is.SNAPSHOT if self._dated(n) else said.get(n.rel, Is.UNBOUND) for n in self.notes.values()}
        # A harmless change to the code of a note that was bound as found doesn't mean that anybody has read the note.
        kinds |= {n: Is.FOUND_UNCHECKED for r in audit.benign
                  if kinds.get(n := self.named(r.note)) is Is.BENIGN and r.stamp and r.stamp.reason == st.FOUND}
        was_dated = {self.named(r.note) for r in audit.reports if ck.WAS_DATED in r.reasons}

        def those(*wanted: Is) -> list[str]:
            return [rel for rel, kind in kinds.items() if kind in wanted]

        good, found, dated, rest = those(Is.FRESH, Is.BENIGN), those(Is.FOUND_UNCHECKED), those(Is.SNAPSHOT), those(Is.UNBOUND)
        no_stamp, unsaid = those(Is.EDITED_UNCOMMITTED, Is.UNCOVERED), those(Is.UNKNOWN)
        undated = [n for n in those(Is.UNCOVERED) if n in was_dated]
        edited = [n for n in no_stamp if n not in undated]
        unchecked = [n for n in audit.unchecked if (self.ws.vault / n).is_file()]  # a sparse checkout is checked with what it leaves out
        never = f" `asbuilt stamp --all` binds those that name something ({len(unchecked)})." if unchecked else ""
        unparsed = au.unparsed(audit.reports)
        if not (good or bad or found or no_stamp or unsaid or unparsed):
            self.say("trust", "Which notes to trust", ["- No note is bound to code, so nothing checks what they say about it." + never])
            return
        lines = [f"- {_n(len(good), 'note')} checked against the code since it last changed."] if good else []
        if bad:
            lines.append(f"- {_n(len(bad), 'note')} naming code that has changed since, so read the code instead:")
            lines += [f"  - {l}" for l in au.summary_lines(bad)[:8]] + ([f"  - … and {len(bad) - 8} more (`asbuilt verify`)"] if len(bad) > 8 else [])
        if found:
            lines.append(f"- {_n(len(found), 'note')} bound as found, and never checked by anybody: " + cut(", ".join(found), 200))
        if edited:
            lines.append(f"- {_n(len(edited), 'note')} edited since the last check: {cut(', '.join(edited), 200)}")
        if undated:
            lines.append(f"- {_n(len(undated), 'note')} stamped as a dated record and no longer one, so nothing checks "
                         f"{'them' if len(undated) > 1 else 'it'} until `asbuilt ack` does: {cut(', '.join(undated), 200)}")
        if unparsed:
            lines.append(f"- N{unparsed[1:]}")
        if unsaid:
            lines.append(f"- {_n(len(unsaid), 'note')} of which the check can't say anything (`asbuilt verify` says why): {cut(', '.join(unsaid), 200)}")
        often = sorted(((times, n) for note, times in audit.ack_counts.items() if times >= MANY_ACKS and (n := self.named(note)) in self.notes),
                       reverse=True)
        if often:
            lines.append(f"- Acked {MANY_ACKS} times or more since anyone edited them, so read their general claims with care: "
                         + ", ".join(f"{note} ({times})" for times, note in often[:6]))
        if dated:
            lines.append(f"- {_n(len(dated), 'dated record')} of what was true then.")
        if rest:
            lines.append(f"- {len(rest)} not bound to code, so nothing checks {'them' if len(rest) > 1 else 'it'}." + never)
        self.say("trust", "Which notes to trust", lines)

    def _section(self, hit: SectionHit) -> str:
        """The section to read, where that says more than the name of the note: not if it is the note's own title."""
        heading, title = (unicodedata.normalize("NFC", x) for x in (hit.heading, hit.note.title))  # a Mac can have a file's name in the other form
        if heading.lower() == title.lower() or hit.line == vt.title_line(hit.note):
            return ""
        name = cut(heading, 100)
        if name.count("`") % 2:  # half a pair of them would run on into what follows
            name = name.replace("`", "").strip()
        return f" (§ {name})" if name else ""

    def _line(self, note: Note, why: str = "", section: str = "") -> str:
        flag = f" **{self.changed[note.rel].upper()}**" if note.rel in self.changed else ""
        size = f"~{note.tokens:,} tokens" + (": read the part you need" if note.tokens > 8000 else "")
        return f"- `{self.path(note)}`{section} ({size}){flag}" + (f" [{why}]" if why else "") + (f": {cut(note.summary, 170)}" if note.summary else "")

    def _dated(self, n: Note) -> bool:
        return self.ws.is_snapshot(n.rel, n.text)

    def running(self) -> list[str]:
        """Where the project says how to build, run and test it, if a heading says so."""
        out, seen = [], set()
        for name in ("README.md", "CONTRIBUTING.md", "AGENTS.md", "CLAUDE.md"):
            p = self.repo / name
            if not p.is_file() or p.resolve() in seen:  # one is often a link to another
                continue
            seen.add(p.resolve())
            for s in vt.sections(p.read_text(encoding="utf-8", errors="replace")):
                words = {*re.findall(r"\w+", s.title.lower())}
                if s.level > 1 and words & _RUNNING and words <= _RUNNING | _FILLER:
                    out.append(f"`{name}` line {s.start} ({s.title})")
        return [f"- To build, run or test: {', '.join(out[:4])}"] if out else []

    def reading(self) -> None:
        if self.about:
            self.say("task", f"Read for: {' '.join(self.about)}",
                     [self._line(h.note, section=self._section(h)) for h in self.matched()] or ["- No note's title, summary, headings, text or bindings match."])
            return
        def offered(n: Note) -> bool:
            return n is not self.home and not vt.is_decision_log(n.rel, self.vault.memory) and not vt.is_folder_note(n, self.vault.memory)
        s = vt.find(self.home.text, vt.READING) if self.home else None
        first = [n for n in vt.linked("\n".join(s.lines), self.notes.values()) if offered(n)][:5] if s else []
        lines = self.running() + [self._line(n) for n in first]
        # What the code has been doing lately, by the notes bound to it.
        hits: dict[str, set[str]] = {}
        lately = {*self.git(*self.log("-15", "--first-parent", "-m", "--name-only", "--format=")), *gitx.changed_files(self.repo)}
        for doc, target in self.bindings:
            if (path := target.split("#", 1)[0]) in lately:
                hits.setdefault(doc, set()).add(path)
        busy = [n for rel in sorted(hits, key=lambda r: (-len(hits[r]), r)) if (n := self.notes.get(rel)) and offered(n) and n not in first and not self._dated(n)]
        lines += [self._line(n, f"{len(hits[n.rel])} of its files changed in the last 15 commits") for n in busy[:8 - len(first)]]
        self.say("read", "Read next, as far as the task needs", lines)

    def matching(self, limit: int = 6) -> list[Note]:
        """Notes about the task, as `matched` ranks them."""
        return [h.note for h in self.matched(limit)]

    def matched(self, limit: int = 6) -> list[SectionHit]:
        """Notes about the task, each by its best section: those that use its words, and those bound to code that it names. Dated records
        come last. What a binding adds is on the scale of the words' scores, which differs from vault to vault: a symbol counts for more the
        fewer notes are bound to one of that name, and a path that the task names for more than any words and symbols do."""
        task = " ".join(self.about)
        hits = {h.note.rel: h for h in vt.rank_sections(task, self.notes.values())}
        # Titles and headings may have more than the words themselves: `expire` is the start of one, and `cardState` is two. Those come after.
        alike = vt.scores(task, self.notes.values())
        hits = {rel: SectionHit(self.notes[rel], "", 1, 0.0) for rel in alike} | hits
        by_file, by_symbol = self._bound_to_the_task()

        def add(rel: str, points: float) -> None:
            hit = hits.get(rel) or SectionHit(self.notes[rel], "", 1, 0.0)
            hits[rel] = hit._replace(score=hit.score + points)
        for bound in by_symbol.values():
            for rel in bound:
                add(rel, 1.5 * math.log(1 + (len(self.notes) - len(bound) + 0.5) / (len(bound) + 0.5)))
        a_file = max([1.0, *(h.score for h in hits.values())]) + 2.0
        for rel, files in by_file.items():
            add(rel, a_file * len(files))
        return sorted(hits.values(), key=lambda h: (self._dated(h.note), -h.score, -alike.get(h.note.rel, 0), h.note.rel))[:limit]

    def _bound_to_the_task(self) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
        """The files that the task names by a path, for each note that is bound to them; and the notes that are bound to a symbol, for each
        symbol that the task names. A word counts as one if it is written like one, or if the task is nothing but such names: `state` and
        `run` are functions in most projects, and in a sentence they are words."""
        one: Callable[[str], str] = lambda text: unicodedata.normalize("NFC", text)  # a Mac's shell completes a code file's name in the other form
        bound = [(doc, *one(target).partition("#")[::2]) for doc, target in self.bindings if doc in self.notes]

        def at(said: str) -> tuple[str, list[tuple[str, str]]]:
            """The path in a word, "" if there is none, and what is bound to it, which may be nothing."""
            # `app/(shop)` is a folder, and in "(see src/a.py#pay())." there is a file. `src/a.py:42` is a line of one.
            forms, here = [*_peeled(said), _bare(said)], ""
            for path in dict.fromkeys((*forms, *(re.sub(r"(:\d+)+$", "", form) for form in forms[-2:]))):
                path = path.removeprefix(one(f"{self.repo.resolve()}/")).removeprefix("./")
                file, _, symbol = path.rstrip("/.").partition("#")
                there = [(doc, f) for doc, f, s in bound if file and (f == file and symbol in ("", s) or not symbol and f.startswith(file + "/"))]
                exists = bool(file) and not path.startswith("/") and os.path.exists(self.repo / file)
                if there or exists and not symbol:
                    return file, there
                here = here or (file if exists else "")  # and no more than that, unless a later form has the symbol right
            return here, []
        args = [*map(one, self.about)]
        words = [w for a in args for w in a.split()]
        found = {said: at(said) for said in dict.fromkeys((*args, *words))}  # an argument can be a path with a space in it
        # `tests` in a sentence is a word, and a folder too in most projects. With a slash, or if all of the task is paths, it is the folder.
        all_paths = all(found[a][0] or all(found[w][0] for w in a.split()) for a in args)
        by_file: dict[str, set[str]] = {}
        for said, (path, there) in found.items():
            for doc, f in there:
                if all_paths or "/" in said or f == path:
                    by_file.setdefault(doc, set()).add(f)
        known = {symbol for *_, symbol in bound if symbol}
        all_names = all(_bare(w) in known or "/" in found[w][0] or any(f == found[w][0] for _, f in found[w][1]) for w in words)
        names: set[str] = set()
        for w in words:
            path, _, symbol = w.partition("#")
            if "/" in path and not symbol and found[w][0]:
                continue  # the folders of a path are no symbols
            text = symbol or w
            for m in re.finditer(r"\w[\w.]*", text):
                name = m[0].rstrip(".")
                if all_names or symbol or "`" in w or re.match(r"\((?!s\))", text[m.end():]) or re.search(r"[\d_.]", name) or name != name.lower():
                    names.add(name)
        by_symbol: dict[str, set[str]] = {}
        for doc, _, symbol in bound:
            if symbol in names:
                by_symbol.setdefault(symbol, set()).add(doc)
        return by_file, by_symbol

    def render(self, max_chars: int | None = None, audit_timeout: float | None = None) -> str:
        """`max_chars`: no longer than that, whatever is in the vault. `audit_timeout`: how many seconds the check of the notes may take,
        beside the rest, before the brief does without it."""
        until = None if audit_timeout is None else time.monotonic() + audit_timeout
        late = f"drift check timed out (>{audit_timeout:g}s); run asbuilt verify" if audit_timeout is not None else ""
        to_copy = None if audit_timeout is None else min(audit_timeout / 2, 4.0)
        audit: Future[tuple[au.VaultAudit | str, Mapping[tuple[str, str], str]]]
        with contextlib.ExitStack() as stack:
            try:
                # Of a sparse checkout the check needs a complete copy. It is made here, because the thread ends with the command and
                # wouldn't tidy it up. It gets half of the time, and 4 seconds at most: what is too large to copy also takes long to remove.
                root = stack.enter_context(staged.complete(self.repo, self.vault_rel, to_copy))
                ws = self.ws if root == self.repo else self.ws.with_files_root(root)
                audit = _aside(lambda: self.audit(ws, until, late))  # drift takes seconds on a large vault; git and the notes don't wait for it
            except subprocess.TimeoutExpired as e:
                limit = to_copy if to_copy is not None else math.ceil(e.timeout)  # Python 3.12 has in it what was left of the time
                with contextlib.suppress(drift_io.DriftError):
                    self.lock = drift_io.lock(self.repo)
                audit = Future()
                audit.set_result((f"this sparse checkout took too long to complete (>{limit:g}s); run asbuilt verify", self.lock))
            title = next((s.title for s in vt.sections(self.home.text)), "") if self.home else ""
            title = self.repo.resolve().name if title.lower() in ("", *vt.HOMES) else title
            intro = cut(self.home.summary, 350) if self.home else ""
            self.parts = [Part("top", "", [f"# {title}: brief, {day_of(self.now)}", *(["", intro] if intro else [])])]
            self.checkout()
            self.status()
            self.session()
            self.decisions()
            if wait([audit], None if until is None else max(0.0, until - time.monotonic())).done:
                said, lock = audit.result()
            else:
                said, lock = late, self.lock
                wait([audit], 1.0)  # drift is being stopped, and would outlive this command
            self.bind(lock)
            self.trust(said)
        self.reading()
        end = "Look things up in the vault as you need them; `asbuilt brief <words or paths>` finds the notes about a task."
        return _text(self.parts, end) if max_chars is None else _fitted(self.parts, end, max_chars)


def grown(repo: Path, snap: Path, vault_rel: str, notes: list[str], memory: MemoryConfig) -> list[str]:
    """A line for a home note that this commit takes past what an agent should read first: said once."""
    out = []
    limit = memory.home_max_words
    for note in notes if limit else ():
        if not vt.is_home(note, memory):
            continue
        now = len((snap / vault_rel / note).read_text(encoding="utf-8").split())
        was = len((gitx.blob_at(repo, "HEAD", f"{vault_rel}/{note}") or "").split())
        if was <= limit < now:
            out.append(f"{vault_rel}/{note} is {now:,} words, more than a fresh agent should have to read first. Move what is finished "
                       "to a session log, and keep the status to what is true now.")
    return out


def brief(repo: str | Path, vault_rel: str, about: list[str] | None = None, *, max_chars: int | None = None,
          audit_timeout: float | None = None) -> str:
    if not (Path(repo) / vault_rel).is_dir():
        raise au.CannotVerify(f"there is no vault at {vault_rel}")
    if not gitx.run(repo, "rev-parse", "--git-dir", check=False):
        raise au.CannotVerify(f"{Path(repo).resolve()} is not a git repository")
    return Brief(Path(repo), vault_rel, about).render(max_chars, audit_timeout)
