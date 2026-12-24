"""`asbuilt brief`: what a fresh agent needs before it starts, in about 2,000 tokens (P47).

Agents told to "get up to speed" spent 18 to 23 calls and 50,000 to 70,000 tokens rebuilding the same
picture: the home note, the git log, the newest session log, the end of the decision log. This prints that
picture, says how old each part is, and names the few notes worth reading in full.

It needs no setup. It reads what vaults already have: a home note (`Home.md`, `Start Here.md`) with a status
and a reading order, a decision log, a folder of session logs. What a vault lacks is left out, and so is what
a shallow clone can't know. Everything quoted is the notes' own text, newest first by the dates it carries or
by `git blame`, because a status that nobody updated reads as well as one that is right.
"""

from __future__ import annotations

import datetime as dt
import functools
import re
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import takewhile
from pathlib import Path
from typing import NamedTuple

from . import audit as au, checker as ck, config, drift_io, gitx, names, stamp as stp, stamps as st
from .mentions import frontmatter_end

HOMES = ("home", "start here", "index", "readme", "status")
HOME_MAX_WORDS = 2000  # longer, and a fresh agent spends its first call on history; three adopters' were at 4,000-6,000
MANY_ACKS = 5  # rare (7 notes of 572 in five vaults), and what a fresh reader of one found out of date
STATUS = re.compile(r"\bstatus\b|where (things|we) (are|stand)", re.I)
READING = re.compile(r"\breading order\b|\bread (first|next)\b|start here", re.I)
OPEN = re.compile(r"\b(open|proposed|awaiting|undecided|questions?|should (be )?review(ed)?)\b", re.I)
NEXT = re.compile(r"\b(next|open|left|remaining|todo|hand-?over)\b", re.I)
UP_NEXT = re.compile(r"\W*(what['’]s )?(next|to ?do|remaining)\b(?!\.\w)", re.I)  # how a status entry about it begins; not Next.js
DECISIONS = re.compile(r"decisions?( log)?", re.I)
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+|^\||^#{2,6}\s")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ROW_DATE = re.compile(r"[\W_]*(?:[A-Za-z]{0,6}[-.]?\d{1,4}[a-z]?[\W_]+)?(\d{4}-\d{2}-\d{2})\b")  # what a row opens with: `D4 (2026-11-03): …`
_CELL_DATE = re.compile(r"(?:^|— )[*_~]*(\d{4}-\d{2}-\d{2})\b")
DAY = 86400

# Headings that say how to run a project and nothing else: "Run it", "Build and test", "Development".
_RUNNING = frozenset("run running build building test tests testing setup develop developing development".split())
_FILLER = frozenset("and check checking checks commands how it local locally project set the this to up".split())
# Words of a task that say nothing about which note it needs.
_COMMON = frozenset("a add an and are as at be by can do does fix for from how if in into is it its make need new of on or our "
                    "should so that the their them then there this to use uses was we what when where which why will with you your".split())


@dataclass
class Note:
    rel: str  # from the vault
    text: str

    @property
    def title(self) -> str:
        return Path(self.rel).stem

    @property
    def tokens(self) -> int:
        return len(self.text) // 4

    @property
    def opening(self) -> str:
        """The frontmatter's `summary`, else the first paragraph of prose."""
        lines = self.text.split("\n")
        end = frontmatter_end(lines)
        return _described(lines[:end]) or _first_paragraph(lines[end:])

    @property
    def summary(self) -> str:
        """The frontmatter's `summary`, else the first sentence of prose."""
        lines = self.text.split("\n")
        end = frontmatter_end(lines)
        return _described(lines[:end]) or re.split(r"(?<=[.!?])\s", _first_paragraph(lines[end:]))[0]


def _described(head: list[str]) -> str:
    """The frontmatter's `summary` or `description`: on the key's line, on the indented lines below it, or both."""
    for i, l in enumerate(head):
        if m := re.match(r"(?:summary|description):\s*(?:[|>][-+\d]*\s*$)?(.*)", l):
            below = takewhile(lambda x: x.startswith((" ", "\t")) or not x.strip(), head[i + 1:])
            text = " ".join(x.strip() for x in (m[1], *below) if x.strip())
            if text := re.sub(r"^([\"'])(.*)\1$", r"\2", text):
                return text
    return ""


def _first_paragraph(lines: list[str]) -> str:
    out: list[str] = []
    fence = False
    for l in lines:
        l = "" if re.match(r"^>\s*\[![\w-]+\]", l) else l.removeprefix(">").strip()  # a callout's title says "Role"
        if l.startswith("```"):
            fence, l = not fence, ""
        if l and not fence and not re.match(r"[#|-]|[*+]\s|\d+[.)]\s|!\[|<!--", l):
            out.append(l)
        elif out:
            break
    return " ".join(out)


@dataclass
class Section:
    title: str
    level: int
    start: int  # 1-based line of the heading
    end: int  # its last line
    lines: list[str]  # without the heading


def sections(text: str) -> list[Section]:
    lines = text.split("\n")
    heads, fence = [], False
    for i, l in enumerate(lines):
        if l.lstrip().startswith("```"):
            fence = not fence
        elif not fence and (m := _HEADING.match(l)):
            heads.append((i, len(m[1]), m[2]))
    out = []
    for k, (i, level, title) in enumerate(heads):
        end = next((j for j, lv, _ in heads[k + 1:] if lv <= level), len(lines))
        out.append(Section(title, level, i + 1, end, lines[i + 1:end]))
    return out


def find_all(text: str, pattern: re.Pattern) -> list[Section]:
    """The sections with such a heading and something in them."""
    # An H1 holds the whole note, so it is never "the status section" of anything else.
    return [s for s in sections(text) if s.level > 1 and pattern.search(s.title) and any(l.strip() for l in s.lines)]


def find(text: str, pattern: re.Pattern) -> Section | None:
    return next(iter(find_all(text, pattern)), None)


def _tidy(text: str) -> str:
    text = re.sub(r"\[\[([^\]|#\\]+)[^\]]*\]\]", r"[[\1]]", text)  # a link's section and alias cost more than they say here
    return re.sub(r"\s+", " ", text).strip()


def cut(text: str, chars: int) -> str:
    text = _tidy(text)
    return text if len(text) <= chars else text[:chars].rsplit(" ", 1)[0].rstrip(",;:. ") + " …"


def _fit(texts: list[str], room: int, each: int) -> list[str]:
    """As many of these, from the first, as `room` characters hold: `each` at most for one, or more where the
    others leave room."""
    texts, sizes = [_tidy(t) for t in texts], []
    for t in texts:
        if room < 100:
            break
        sizes.append(min(len(t), each, room))
        room -= sizes[-1]
    for i, size in enumerate(sizes):
        sizes[i] += (more := min(len(texts[i]) - size, room))
        room -= more
    return [cut(t, size) for t, size in zip(texts, sizes)]


def _ago(ts: float, now: float) -> str:
    d = int((now - ts) // DAY)
    return "today" if d < 1 else "yesterday" if d == 1 else f"{d} days ago"


def _n(count: int | str, thing: str) -> str:
    return f"{count} {thing}" if str(count) == "1" else f"{count} {thing}s"


def _day(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def blame(repo: Path, path: str, shallow: bool = False) -> dict[int, tuple[float, str]]:
    """Line → (when it was written, by which commit). An uncommitted line has no commit. A shallow clone's
    oldest commit takes the blame for all that came before it, so what it is blamed for is left out."""
    p = subprocess.run(["git", "-C", str(repo), "blame", "-p", "--", path], capture_output=True, text=True, errors="replace", timeout=60)
    out: dict[int, tuple[float, str]] = {}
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


class Item(NamedTuple):
    """A paragraph, bullet, table row or heading, on lines `start` to `end`."""
    start: int
    end: int
    text: str

    def written(self, ages: dict[int, tuple[float, str]]) -> tuple[float, str] | None:
        """When its newest line was, and by which commit; None where that isn't known."""
        return max((ages[n] for n in range(self.start, self.end + 1) if n in ages), key=lambda a: (a[0], not a[1]), default=None)


def _items(lines: list[str], first: int) -> list[Item]:
    out: list[Item] = []
    new = True
    for i, l in enumerate(lines, first):
        if not l.strip() or re.match(r"^\|[\s:|-]+\|?$", l):  # blank, or a table's ruler
            if l.strip() and out:
                out.pop()  # the row above it is the header
            new = True
            continue
        if new or _ITEM.match(l) and (not l.startswith(("  ", "\t")) or UP_NEXT.match(_plain(l))):
            out.append(Item(i, i, l.strip()))
        else:
            out[-1] = Item(out[-1].start, i, out[-1].text + " " + l.strip())
        new = False
    return out


def _plain(item: str) -> str:
    if item.startswith("|"):
        item = " — ".join(c.strip() for c in re.split(r"(?<!\\)\|", item) if c.strip())
    return re.sub(r"^\s*(?:[-*+]|\d+[.)]|#{1,6})\s+", "", item)


def _own_date(item: str) -> tuple[str, str]:
    """The date that a row of a list carries ("" if none), and its text without it."""
    text = _plain(item)
    m = _DATE.search(text) if item.startswith("#") else _CELL_DATE.search(text) if item.startswith("|") else _ROW_DATE.match(text)
    if not m:
        return "", text
    day = _DATE.search(text, m.start()) or m  # the other two patterns are this one, with what may stand before it
    before, after = text[:day.start()].strip(" *_~—–:,-(["), text[day.end():].lstrip(" *_~—–:,-)]")
    if after.count("**") % 2:
        after = "**" + after  # the date was in the bold part
    return day[0], f"{before}: {after}" if before and after else before or after


def _rows(items: list[Item]) -> list[tuple[str, str, Item]]:
    """A log's entries: (its own date, its text, where). A heading is one if it has a date, or is under a
    heading that is only a date; such a heading dates what is right below it. Among more rows that carry a
    date, a dated heading is only the title of a section."""
    out = []
    alone = 0  # rows with a date of their own
    under, depth, below = "", 0, False
    for i in items:
        day, text = _own_date(i.text)
        if i.text.startswith("#"):
            level = len(i.text) - len(i.text.lstrip("#"))
            below = bool(day and not text)
            if below or level <= depth:
                under, depth = day if below else "", level
            day = day or under
            if not day:
                continue
        elif below:
            day = day or under
        elif not _ITEM.match(i.text):
            continue
        if text:
            out.append((day, text, i))
            alone += bool(day and not i.text.startswith("#") and _own_date(i.text)[0])
    rows = [r for r in out if not r[2].text.startswith("#")]
    return rows if alone > len(out) - len(rows) else out


def _words(text: str) -> set[str]:
    """`sessionExpiry`, `session_expiry` and "Sessions: expiry" have the same words."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text).lower()
    return {w.removesuffix("s") if len(w) > 3 else w for w in re.findall(r"[^\W_]{2,}", text) if w not in _COMMON}


def _is_folder_note(n: Note) -> bool:
    """`Sessions/Sessions.md`, and any other that only says what its folder is."""
    return Path(n.rel).parent.name == n.title and (n.tokens < 100 or "session" in n.title.lower())


def _stale(r: ck.Report | None) -> bool:
    return r is not None and ck.classify_report(r) is ck.ReportDisposition.ACTIONABLE


def _load(vault: Path) -> dict[str, Note]:
    out = {}
    for p in sorted(vault.rglob("*.md")):
        rel = p.relative_to(vault).as_posix()
        if not names.in_hidden(rel) and "Templates/" not in rel:
            try:
                out[rel] = Note(rel, p.read_text(encoding="utf-8", errors="replace"))
            except OSError:  # a link to nothing, or a folder with such a name
                pass
    return out


class Brief:
    def __init__(self, repo: Path, vault_rel: str, about: list[str] | None = None, now: float | None = None):
        self.repo, self.vault_rel, self.about = Path(repo), vault_rel, about or []
        self.vault = self.repo / vault_rel
        self.now = now or dt.datetime.now().timestamp()
        self.notes = _load(self.vault)
        top = [n for n in self.notes.values() if "/" not in n.rel]
        self.home = next((n for h in HOMES for n in top if n.title.lower() == h), None) \
            or next((n for n in top if find(n.text, STATUS)), None)
        self.shallow = self.git("rev-parse", "--is-shallow-repository") == ["true"]
        self.status_day = ""  # when the status was written, once known
        self.reports: dict[str, ck.Report] = {}
        self.out: list[str] = []

    def git(self, *args: str) -> list[str]:
        return [l for l in gitx.run(self.repo, *args, check=False).split("\n") if l]

    def log(self, *args: str) -> list[str]:
        """`git log`, without a shallow clone's oldest commit: that one seems to have added everything."""
        return ["-c", "core.quotePath=false", "log", *(["--min-parents=1"] if self.shallow else []), *args]

    @functools.cached_property
    def bindings(self) -> list[tuple[str, str]]:
        """(note, code) for each binding; none while `drift.lock` can't be read, which `trust` says."""
        prefix = f"{self.vault_rel}/"
        try:
            return [(doc.removeprefix(prefix), target) for doc, target in drift_io.lock(self.repo) if doc.startswith(prefix)]
        except drift_io.DriftError:
            return []

    def path(self, note: Note | str) -> str:
        return f"{self.vault_rel}/{note.rel if isinstance(note, Note) else note}"

    def say(self, title: str, lines: list[str]) -> None:
        if lines:
            self.out += [f"## {title}", *lines, ""]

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
        self.say("This checkout", lines + self.elsewhere())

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
                    if self._is_log(n.removeprefix(f"{self.vault_rel}/"))]
            out.append(f"- Not merged here: `{name}`, {_n(len(self.git('rev-list', f'HEAD..{sha}')), 'commit')}, last {_ago(float(when), self.now)}"
                       + (f"; its session log: `git show {shlex.quote(f'{name}:{logs[-1]}')}`" if logs else ""))
        return out

    def status(self) -> None:
        if not self.home:
            return
        s = find(self.home.text, STATUS)
        if s is None:
            self.say("Latest commits", self.commits("-6")[:6])
            return
        ages = blame(self.repo, self.path(self.home), self.shallow)
        written = Item(s.start + 1, s.end, "").written(ages)
        code: list[str] = []
        if written and written[1]:
            when, code = f"written {_day(written[0])}, {_ago(written[0], self.now)}", self.since(written[1])
        elif written:
            when = "edited, not committed"
        elif self.git("ls-tree", "HEAD", "--", self.path(self.home)):
            when, code = "age unknown", self.commits("HEAD")  # older than all that this clone knows about
        else:
            when = "not committed"
        self.status_day = _day(written[0]) if written else ""
        count = ("" if written else "at least ") + _n(len(code), "commit")
        lines = [f"- **It may be out of date: {count} to the code came after it.**"] if code else []
        self.say(f"Status, from {self.path(self.home)} ({when})", lines + self.entries(s, ages))
        if code or written and written[1]:
            self.say(f"Since that status: {count} to the code" if code else "Since that status",
                     code[:8] + ([f"- … and {len(code) - 8} more"] if len(code) > 8 else []) or ["- No commit has changed anything but notes."])

    def entries(self, s: Section, ages: dict[int, tuple[float, str]]) -> list[str]:
        """What says what is next, then the newest, until the space is used; shown in the note's own order."""
        def newest(some: list[Item]) -> list[Item]:
            return sorted(some, key=lambda i: -(i.written(ages) or (0,))[0])
        items, coming, under = _items(s.lines, s.start + 1), [], False
        for i in items:
            if i.text.startswith("#"):
                under = bool(UP_NEXT.match(_plain(i.text)))
            if under or UP_NEXT.match(_plain(i.text)):
                coming.append(i)
        first = newest(coming)[:3]
        ranked = first + [i for i in newest(items) if i not in first]
        shown = _fit([_plain(i.text) for i in ranked], 1700, 420)
        left = len(items) - len(shown)
        return [f"- {text}" for _, text in sorted(zip(ranked, shown))] + ([f"- ({left} more in the note)"] if left else [])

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

    def _is_log(self, rel: str) -> bool:
        p = Path(rel)
        return p.suffix == ".md" and "session" in p.parent.as_posix().lower() and p.stem != p.parent.name

    def session(self) -> None:
        prefix = f"{self.vault_rel}/"
        added = {p.removeprefix(prefix): self.now for p in gitx.paths(self.repo, "ls-files", "--others", "--exclude-standard", "--", self.vault_rel)}
        added |= {p.removeprefix(prefix): self.now for p, how in gitx.staged_status(self.repo).items() if how == "A"}
        when = 0.0
        for l in self.git(*self.log("--diff-filter=A", "--no-renames", "--name-only", "--format=@%at", "--", self.vault_rel)):
            if l.startswith("@"):
                when = float(l[1:])
            else:
                added.setdefault(l.removeprefix(prefix), when)
        day = {r: d[0] if d else _day(added[r]) for r in self.notes
               if self._is_log(r) and ((d := _DATE.search(Path(r).name)) or r in added)}
        if not day:
            return
        rel = max(day, key=lambda r: (day[r], added.get(r, 0.0)))
        note = self.notes[rel]
        lines = [f"- {cut(note.opening, 400)}"] if note.opening else []
        for s in find_all(note.text, NEXT)[-1:]:
            lines += [f"- {s.title}: {cut(_plain(i.text), 240)}" for i in _items(s.lines, 0)[:5]]
        self.say(f"Newest session log: {self.path(rel)} ({day[rel]}, ~{note.tokens:,} tokens)", lines or ["- (no summary)"])

    def decisions(self) -> None:
        log = min((n for n in self.notes.values() if DECISIONS.fullmatch(n.title)), key=lambda n: (n.rel.count("/"), n.rel), default=None)
        if log is None:
            return
        ages = functools.cache(lambda: blame(self.repo, self.path(log), self.shallow))  # slow on a long log, and most have dates

        def newest(rows: list[tuple[str, str, Item]]) -> list[tuple[str, str]]:
            """(date, text), newest first: by the dates the rows carry, or by git's if none does. Rows of one day
            are in the order of the list, whichever way that runs."""
            if any(day for day, _, _ in rows):
                out = [(day, text) for day, text, _ in rows if day]
            else:
                out = [(_day(w[0]), text) for _, text, i in rows if (w := i.written(ages()))]
            if out and out[0][0] <= out[-1][0]:
                out.reverse()
            return sorted(out, key=lambda r: r[0], reverse=True)

        lines = log.text.split("\n")
        head = frontmatter_end(lines)
        is_open = find_all(log.text, OPEN)
        inside = lambda some, i: any(s.start <= i.start <= s.end for s in some)
        waiting = [s for s in is_open if not _DATE.search(s.title)]
        rows = _rows([i for i in _items(lines[head:], head + 1) if not inside(waiting, i)])
        entries = {r[2].start for r in rows}  # a dated heading is one of them, or it is a section's
        waiting = [s for s in is_open if s in waiting or s.start not in entries]
        made = newest([r for r in rows if not inside(waiting, r[2])])
        out = [f"- {day}: {cut(text, 230)}" for k, (day, text) in enumerate(made[:6]) if k < 3 or self.status_day and day > self.status_day]
        still = []
        for s in waiting:
            items = [i for i in _items(s.lines, s.start + 1) if _ITEM.match(i.text) and "~~" not in i.text[:30]]  # struck through: settled
            if items:
                last = newest([(*_own_date(i.text), i) for i in items])[:1]
                still.append((max([*_DATE.findall(s.title), *(day for day, _ in last)], default=""),
                              f"- {s.title}: {len(items)}." + "".join(f" Latest: {day} — {cut(text, 200)}" for day, text in last)))
        out += [line for _, line in sorted(still, key=lambda x: x[0], reverse=True)[:2]]
        self.say(f"Newest decisions, from {self.path(log)}" + (f" (~{log.tokens:,} tokens: search it, don't read it through)" if log.tokens > 8000 else ""), out)

    def trust(self, reports: list[ck.Report] | str) -> None:
        if isinstance(reports, str):
            self.say("Which notes to trust", [f"- Not checked: {reports}. Treat what notes say about code as unverified."])
            return
        self.reports = {r.note: r for r in reports}
        bad = [r for r in reports if _stale(r)]
        good: list[str] = []
        found: list[str] = []
        edited: list[str] = []
        dated: list[str] = []
        rest: list[str] = []
        for n in self.notes.values():
            r = self.reports.get(n.rel)
            if self._dated(n):
                dated.append(n.rel)
            elif r is None or r.reasons == ["unbound"]:
                rest.append(n.rel)
            elif r.state == ck.UNKNOWN or r.reasons and not _stale(r):  # with code that wasn't compared
                edited += [n.rel] if r.reasons == [ck.EDITED] else []  # `unparsed` names the others
            elif not _stale(r):
                (found if r.state == ck.FRESH and r.stamp and r.stamp.reason == st.FOUND else good).append(n.rel)
        unchecked = stp.unchecked(self.repo, self.vault_rel)
        never = f" `asbuilt stamp --all` binds those that name something ({len(unchecked)})." if unchecked else ""
        unparsed = au.unparsed(reports)
        if not (good or bad or found or edited or unparsed):
            self.say("Which notes to trust", ["- No note is bound to code, so nothing checks what they say about it." + never])
            return
        lines = [f"- {_n(len(good), 'note')} checked against the code since it last changed."] if good else []
        if bad:
            lines.append(f"- {_n(len(bad), 'note')} naming code that has changed since, so read the code instead:")
            lines += [f"  - {l}" for l in au.summary_lines(bad)[:8]] + ([f"  - … and {len(bad) - 8} more (`asbuilt verify`)"] if len(bad) > 8 else [])
        if found:
            lines.append(f"- {_n(len(found), 'note')} bound as found, and never checked by anybody: " + cut(", ".join(found), 200))
        if edited:
            lines.append(f"- {_n(len(edited), 'note')} edited since the last check: {cut(', '.join(edited), 200)}")
        if unparsed:
            lines.append(f"- N{unparsed[1:]}")
        said = st.load(self.vault)
        often = sorted(((times, r.note) for r in reports if r.state != ck.SNAPSHOT and r.note in self.notes
                        and (times := st.acked(said.for_note(r.note), st.note_hash(self.notes[r.note].text))) >= MANY_ACKS), reverse=True)
        if often:
            lines.append(f"- Acked {MANY_ACKS} times or more since anyone edited them, so read their general claims with care: "
                         + ", ".join(f"{note} ({times})" for times, note in often[:6]))
        if dated:
            lines.append(f"- {_n(len(dated), 'dated record')} of what was true then.")
        if rest:
            lines.append(f"- {len(rest)} not bound to code, so nothing checks {'them' if len(rest) > 1 else 'it'}." + never)
        self.say("Which notes to trust", lines)

    def _line(self, note: Note, why: str = "") -> str:
        r = self.reports.get(note.rel)
        flag = f" **{r.state.upper()}**" if r and _stale(r) else ""
        size = f"~{note.tokens:,} tokens" + (": read the part you need" if note.tokens > 8000 else "")
        return f"- `{self.path(note)}` ({size}){flag}" + (f" [{why}]" if why else "") + (f": {cut(note.summary, 170)}" if note.summary else "")

    def linked(self, text: str) -> list[Note]:
        """The notes a text links to, in order: `[[Note]]`, `[[Folder/Note|shown]]`, `[shown](Note.md)`."""
        by_name: dict[str, Note] = {}
        for n in self.notes.values():
            by_name.setdefault(n.title.lower(), n)
            by_name[n.rel.removesuffix(".md").lower()] = n
        out = []
        for m in re.finditer(r"\[\[([^\]|#\\]+)[^\]]*\]\]|\]\(([^)#\s]+?)(?:\.md)?(?:#[^)]*)?\)", text):
            to = by_name.get((m[1] or m[2]).strip().replace("%20", " ").removeprefix("./").lower())
            if to and to not in out:
                out.append(to)
        return out

    def _dated(self, n: Note) -> bool:
        return config.is_snapshot(self.repo, n.rel, n.text)

    def running(self) -> list[str]:
        """Where the project says how to build, run and test it, if a heading says so."""
        out, seen = [], set()
        for name in ("README.md", "CONTRIBUTING.md", "AGENTS.md", "CLAUDE.md"):
            p = self.repo / name
            if not p.is_file() or p.resolve() in seen:  # one is often a link to another
                continue
            seen.add(p.resolve())
            for s in sections(p.read_text(encoding="utf-8", errors="replace")):
                words = {*re.findall(r"\w+", s.title.lower())}
                if s.level > 1 and words & _RUNNING and words <= _RUNNING | _FILLER:
                    out.append(f"`{name}` line {s.start} ({s.title})")
        return [f"- To build, run or test: {', '.join(out[:4])}"] if out else []

    def reading(self) -> None:
        if self.about:
            self.say(f"Read for: {' '.join(self.about)}",
                     [self._line(n) for n in self.matching()] or ["- No note's title, summary, headings or bindings match."])
            return
        def offered(n: Note | None) -> bool:
            return n is not None and n is not self.home and not DECISIONS.fullmatch(n.title) and not _is_folder_note(n)
        s = find(self.home.text, READING) if self.home else None
        first = [n for n in self.linked("\n".join(s.lines)) if offered(n)][:5] if s else []
        lines = self.running() + [self._line(n) for n in first]
        # What the code has been doing lately, by the notes bound to it.
        hits: dict[str, set[str]] = {}
        lately = {*self.git(*self.log("-15", "--first-parent", "-m", "--name-only", "--format=")), *gitx.changed_files(self.repo)}
        for doc, target in self.bindings:
            if (path := target.split("#", 1)[0]) in lately:
                hits.setdefault(doc, set()).add(path)
        busy = [n for rel in sorted(hits, key=lambda r: (-len(hits[r]), r)) if (n := self.notes.get(rel)) and offered(n) and n not in first and not self._dated(n)]
        lines += [self._line(n, f"{len(hits[n.rel])} of its files changed in the last 15 commits") for n in busy[:8 - len(first)]]
        self.say("Read next, as far as the task needs", lines)

    def matching(self, limit: int = 6) -> list[Note]:
        """Notes about the task: bound to a path it names, or using its words in the title, summary or headings."""
        score: dict[str, int] = {}
        for a in self.about:
            path = a.removeprefix(f"{self.repo.resolve()}/").removeprefix("./").rstrip("/")
            symbols = re.findall(r"[\w.]+", a)
            for doc, target in self.bindings:
                file, _, sym = target.partition("#")
                if path in (file, target) or file.startswith(path + "/") or sym and sym in symbols:
                    score[doc] = score.get(doc, 0) + 5
        words = _words(" ".join(self.about))
        for n in self.notes.values():
            for points, text in ((4, n.title), (2, n.summary), (1, " ".join(s.title for s in sections(n.text)))):
                there = _words(text)
                hits = sum(w in there or len(w) > 3 and any(x.startswith(w) for x in there) for w in words)  # `expire`: `expired`
                if hits:
                    score[n.rel] = score.get(n.rel, 0) + points * hits
        ranked = sorted((r for r in score if r in self.notes), key=lambda r: (self._dated(self.notes[r]), -score[r], r))
        return [self.notes[r] for r in ranked][:limit]

    def render(self) -> str:
        def check() -> list[ck.Report] | str:
            try:
                reports = au.verify(self.repo, self.vault_rel)
            except (au.CannotVerify, drift_io.DriftError) as e:
                return str(e)
            return au.check_failed(reports) or reports
        with ThreadPoolExecutor(1) as pool:
            reports = pool.submit(check)  # drift takes seconds on a large vault; git and the notes don't wait for it
            title = next((s.title for s in sections(self.home.text)), "") if self.home else ""
            title = self.repo.resolve().name if title.lower() in ("", *HOMES) else title
            self.out = [f"# {title}: brief, {_day(self.now)}", ""]
            if self.home and (intro := self.home.summary):
                self.out += [cut(intro, 350), ""]
            self.checkout()
            self.status()
            self.session()
            self.decisions()
            self.trust(reports.result())
        self.reading()
        self.out.append("Look things up in the vault as you need them; `asbuilt brief <words or paths>` finds the notes about a task.")
        return "\n".join(self.out)


def grown(repo: Path, snap: Path, vault_rel: str, notes: list[str]) -> list[str]:
    """A line for a home note that this commit takes past what an agent should read first: said once."""
    out = []
    for note in notes:
        if "/" in note or Path(note).stem.lower() not in HOMES:
            continue
        now = len((snap / vault_rel / note).read_text(encoding="utf-8").split())
        was = len((gitx.blob_at(repo, "HEAD", f"{vault_rel}/{note}") or "").split())
        if was <= HOME_MAX_WORDS < now:
            out.append(f"{vault_rel}/{note} is {now:,} words, more than a fresh agent should have to read first. Move what is finished "
                       "to a session log, and keep the status to what is true now.")
    return out


def brief(repo: str | Path, vault_rel: str, about: list[str] | None = None) -> str:
    if not (Path(repo) / vault_rel).is_dir():
        raise au.CannotVerify(f"there is no vault at {vault_rel}")
    if not gitx.run(repo, "rev-parse", "--git-dir", check=False):
        raise au.CannotVerify(f"{Path(repo).resolve()} is not a git repository")
    return Brief(Path(repo), vault_rel, about).render()
