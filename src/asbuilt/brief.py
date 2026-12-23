"""`asbuilt brief`: what a fresh agent needs before it starts, in about 2,500 tokens (P47).

Agents told to "get up to speed" spent 18 to 23 calls and 50,000 to 70,000 tokens rebuilding the same
picture: the home note, the git log, the newest session log, the end of the decision log. This prints that
picture, says how old each part is, and names the few notes worth reading in full.

It needs no setup. It reads what vaults already have: a home note (`Home.md`, `Start Here.md`) with a status
and a reading order, a decision log, a folder of session logs. What a vault lacks is left out. Everything
quoted is the notes' own text, newest first by `git blame`, because a status that nobody updated reads as
well as one that is right.
"""

from __future__ import annotations

import datetime as dt
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import affected as af, check as ck, config, drift_io, gitx, names, stamp as stp, stamps as st
from .mentions import frontmatter_end

HOMES = ("home", "start here", "index", "readme", "status")
HOME_MAX_WORDS = 2000  # longer, and a fresh agent spends its first call on history; three adopters' were at 4,000-6,000
MANY_ACKS = 5  # rare (7 notes of 572 in five vaults), and what a fresh reader of one found out of date
STATUS = re.compile(r"\bstatus\b|where (things|we) (are|stand)", re.I)
READING = re.compile(r"\breading order\b|\bread (first|next)\b|start here", re.I)
OPEN = re.compile(r"\b(open|proposed|awaiting|undecided|questions?|should (be )?review(ed)?)\b", re.I)
NEXT = re.compile(r"\b(next|open|left|remaining|todo|hand-?over)\b", re.I)
DECISIONS = re.compile(r"decisions?( log)?", re.I)
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+|^\||^#{2,6}\s")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
DAY = 86400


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
    def summary(self) -> str:
        """The frontmatter's `summary`, else the first sentence of prose."""
        lines = self.text.split("\n")
        end = frontmatter_end(lines)
        for l in lines[:end]:
            if m := re.match(r"(?:summary|description):\s*[\"']?(.+?)[\"']?\s*$", l):
                return m[1]
        for l in lines[end:]:
            l = "" if re.match(r"^>\s*\[![\w-]+\]", l) else l.removeprefix(">").strip()  # a callout's title says "Role"
            if l and not l.startswith(("#", "|", "-", "```", "![", "---", "<!--")):
                return re.split(r"(?<=[.!?])\s", l)[0]
        return ""


@dataclass
class Section:
    title: str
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
        out.append(Section(title, i + 1, end, lines[i + 1:end]))
    return out


def find(text: str, pattern: re.Pattern) -> Section | None:
    # An H1 holds the whole note, so it is never "the status section" of anything else.
    return next((s for s in sections(text) if pattern.search(s.title) and s.end > s.start and any(l.strip() for l in s.lines)
                 and not text.split("\n")[s.start - 1].startswith("# ")), None)


def cut(text: str, chars: int) -> str:
    text = re.sub(r"\[\[([^\]|#]+)[^\]]*\]\]", r"[[\1]]", text)  # a link's section and alias cost more than they say here
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= chars else text[:chars].rsplit(" ", 1)[0].rstrip(",;:. ") + " …"


def _ago(ts: float, now: float) -> str:
    d = int((now - ts) // DAY)
    return "today" if d < 1 else "yesterday" if d == 1 else f"{d} days ago"


def _n(count: int | str, thing: str) -> str:
    return f"{count} {thing}" if str(count) == "1" else f"{count} {thing}s"


def _day(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def blame(repo: Path, path: str, since: str | None = None) -> dict[int, tuple[float, str]]:
    """Line → (when it was last changed, by which commit). An uncommitted line has no commit. With `since`,
    lines older than that are left out, which is what makes a 70,000-word log quick."""
    p = subprocess.run(["git", "-C", str(repo), "blame", "-p", *([f"--since={since}"] if since else []), "--", path],
                       capture_output=True, text=True, errors="replace", timeout=60)
    out: dict[int, tuple[float, str]] = {}
    when: dict[str, float] = {}
    old: set[str] = set()
    sha, line = "", 0
    for l in p.stdout.split("\n"):
        if m := re.match(r"([0-9a-f]{40,64}) \d+ (\d+)", l):
            sha, line = m[1], int(m[2])
        elif l.startswith("committer-time "):
            when[sha] = float(l.split()[1])
        elif l == "boundary" and since:
            old.add(sha)
        elif l.startswith("\t") and sha not in old:
            out[line] = (when.get(sha, 0.0), "" if set(sha) == {"0"} else sha)
    return out


def _items(lines: list[str], first: int) -> list[tuple[int, str]]:
    """A section's paragraphs, bullets and table rows: (line of its first line, text)."""
    out: list[tuple[int, str]] = []
    new = True
    for i, l in enumerate(lines, first):
        if not l.strip() or re.match(r"^\|[\s:|-]+\|?$", l):  # blank, or a table's ruler
            if l.strip() and out:
                out.pop()  # the row above it is the header
            new = True
            continue
        if new or _ITEM.match(l) and not l.startswith(("  ", "\t")):
            out.append((i, l.strip()))
        else:
            out[-1] = (out[-1][0], out[-1][1] + " " + l.strip())
        new = False
    return out


def _plain(item: str) -> str:
    if item.startswith("|"):
        item = " — ".join(c.strip() for c in item.strip("|").split("|") if c.strip())
    return re.sub(r"^\s*(?:[-*+]|\d+[.)]|#{1,6})\s+", "", item)


class Brief:
    def __init__(self, repo: Path, vault_rel: str, about: list[str] | None = None, now: float | None = None):
        self.repo, self.vault_rel, self.about = Path(repo), vault_rel, about or []
        self.vault = self.repo / vault_rel
        self.now = now or dt.datetime.now().timestamp()
        self.notes = {r: Note(r, p.read_text(encoding="utf-8", errors="replace")) for p in sorted(self.vault.rglob("*.md"))
                      if not names.in_hidden(r := p.relative_to(self.vault).as_posix()) and "Templates/" not in r}
        top = [n for n in self.notes.values() if "/" not in n.rel]
        self.home = next((n for h in HOMES for n in top if n.title.lower() == h), None) \
            or next((n for n in top if find(n.text, STATUS)), None)
        self.out: list[str] = []

    def git(self, *args: str) -> list[str]:
        return [l for l in gitx.run(self.repo, *args, check=False).split("\n") if l]

    def path(self, note: Note | str) -> str:
        return f"{self.vault_rel}/{note.rel if isinstance(note, Note) else note}"

    def say(self, title: str, lines: list[str]) -> None:
        if lines:
            self.out += [f"## {title}", *lines, ""]

    # --- the parts

    def checkout(self) -> None:
        branch = "".join(self.git("symbolic-ref", "--short", "-q", "HEAD")) or "no branch (detached HEAD)"
        dirty = gitx.changed_files(self.repo) if gitx.has_head(self.repo) else []
        new = gitx.paths(self.repo, "ls-files", "--others", "--exclude-standard")
        lines = [f"- On `{branch}`" + (f", {_n(len(dirty) + len(new), 'file')} uncommitted: "
                 + cut(", ".join((dirty + new)[:6]), 220) if dirty or new else ", nothing uncommitted") + "."]
        counts = "".join(self.git("rev-list", "--left-right", "--count", "@{upstream}...HEAD")).split()
        if len(counts) == 2 and counts != ["0", "0"]:
            lines.append(f"- {_n(counts[1], 'commit')} not pushed, {counts[0]} on the remote not here (as of the last fetch).")
        main = gitx.default_branches(self.repo)
        if branch not in main and (base := next((b for b in sorted(main) if self.git("rev-parse", "-q", "--verify", b)), None)):
            ahead = "".join(self.git("rev-list", "--count", f"{base}..HEAD"))
            lines.append(f"- This branch is {_n(ahead, 'commit')} ahead of `{base}`.")
        for ref in self.git("for-each-ref", "--no-merged", "HEAD", "--sort=-committerdate", "--count=12",
                            "--format=%(refname:short)%09%(committerdate:unix)%09%(objectname)", "refs/heads", "refs/remotes")[:12]:
            name, when, sha = ref.split("\t")
            if name.endswith("/HEAD") or self.now - float(when) > 21 * DAY or any(sha in l for l in self._seen):
                continue
            self._seen.append(sha)
            logs = [n for n in self.git("diff", "--name-only", "--diff-filter=A", f"HEAD...{name}", "--", self.vault_rel)
                    if self._is_log(n)]
            lines.append(f"- Not merged here: `{name}`, {_n(len(self.git('rev-list', f'HEAD..{name}')), 'commit')}, last {_ago(float(when), self.now)}"
                         + (f"; its session log: `git show {name}:{logs[-1]}`" if logs else ""))
            if len(self._seen) == 4:
                break
        self.say("This checkout", lines)

    _seen: list[str] = []

    def status(self) -> None:
        if not self.home:
            return
        s = find(self.home.text, STATUS)
        if s is None:
            self.say("Latest commits", self.commits("-6")[:6])
            return
        ages = {n: a for n, a in blame(self.repo, self.path(self.home)).items() if s.start < n <= s.end}
        items = _items(s.lines, s.start + 1)
        newest = max(ages.values(), key=lambda a: (a[0], not a[1]), default=(self.now, ""))
        # Newest first until the space is used, then in the note's own order.
        picked, room = [], 1700
        for i, text in sorted(items, key=lambda x: -ages.get(x[0], (self.now, ""))[0]):
            if room < 100:
                break
            picked.append((i, short := cut(_plain(text), min(420, room))))
            room -= len(short)
        lines = [f"- {t}" for _, t in sorted(picked)]
        if len(items) > len(picked):
            lines.append(f"- ({len(items) - len(picked)} older entries left out)")
        when = f"written {_day(newest[0])}, {_ago(newest[0], self.now)}" if newest[1] else "edited, not committed"
        self.say(f"Status, from {self.path(self.home)} ({when})", lines)
        if newest[1]:
            since = self.commits(f"{newest[1]}..HEAD")
            self.say(f"Since that status: {_n(len(since), 'commit')} to the code" if since else "Since that status",
                     since[:8] + ([f"- … and {len(since) - 8} more"] if len(since) > 8 else [])
                     or ["- No commit has changed anything but notes."])

    def commits(self, which: str) -> list[str]:
        """Commits to anything but the notes, newest first; a merged pull request by its title, which GitHub
        puts in the merge commit's body."""
        raw = gitx.run(self.repo, "log", "--first-parent", "--format=%h%x1f%cs%x1f%s%x1f%b%x1e", which, "--", ".",
                       f":(exclude){self.vault_rel}", ":(exclude)drift.lock", check=False)
        out = []
        for entry in raw.split("\x1e"):
            sha, day, subject, body = (entry.strip("\n").split("\x1f") + [""] * 4)[:4]
            if m := re.match(r"Merge pull request (#\d+)", subject):
                subject = (body.strip().split("\n")[0] or subject) + f" ({m[1]})"
            if sha:
                out.append(f"- {sha} {day} {cut(subject, 120)}")
        return out

    def _is_log(self, path: str) -> bool:
        p = Path(path)
        return p.suffix == ".md" and "session" in p.parent.name.lower() and p.stem != p.parent.name

    def session(self) -> None:
        logs = {r: n for r, n in self.notes.items() if self._is_log(r)}
        if not logs:
            return
        added: dict[str, float] = {}
        when = 0.0
        for l in self.git("-c", "core.quotePath=false", "log", "-60", "--diff-filter=A", "--no-renames", "--name-only", "--format=@%ct", "--", self.vault_rel):
            if l.startswith("@"):
                when = float(l[1:])
            else:
                added.setdefault(l.removeprefix(self.vault_rel + "/"), when)

        def age(rel: str) -> tuple[str, float]:
            t = added.get(rel, 0.0 if gitx.run(self.repo, "ls-files", "--", self.path(rel), check=False) else self.now)
            d = _DATE.search(Path(rel).name)
            return (d[0] if d else _day(t), t)
        recent = [r for r in logs if r in added or _DATE.search(Path(r).name)] or list(logs)
        rel = max(recent, key=age)
        note = logs[rel]
        lines = [f"- {cut(note.summary, 400)}"] if note.summary else []
        nxt = [s for s in sections(note.text) if NEXT.search(s.title)]
        for i, text in _items(nxt[-1].lines, 0)[:5] if nxt else []:
            lines.append(f"- {nxt[-1].title}: {cut(_plain(text), 240)}")
        self.say(f"Newest session log: {self.path(rel)} ({age(rel)[0]}, ~{note.tokens:,} tokens)", lines or ["- (no summary)"])

    def decisions(self) -> None:
        log = next((n for n in self.notes.values() if DECISIONS.fullmatch(n.title)), None)
        if log is None:
            return
        ages = blame(self.repo, self.path(log), since="30 days ago")
        said = lambda t: re.sub(r"^[*_~ ]*\d{4}-\d{2}-\d{2}[:—– -]*", "", _plain(t))  # its own date, next to the one shown
        rows = [(ages[i][0], i, t) for i, t in _items(log.text.split("\n"), 1) if i in ages and _ITEM.match(t) and (not t.startswith("#") or _DATE.search(t))]
        rows.sort(key=lambda r: (-r[0], -r[1]))
        lines = [f"- {_day(when)}: {cut(said(t), 230)}" for when, _, t in rows[:6]]
        if not rows:
            lines = ["- Nothing new in 30 days."]
        for s in [s for s in sections(log.text) if OPEN.search(s.title)][:2]:
            items = [x for x in _items(s.lines, s.start + 1) if _ITEM.match(x[1]) and "~~" not in x[1][:30]]  # struck through: settled
            if items:
                lines.append(f"- {s.title}: {len(items)}. Latest: {cut(_plain(items[-1][1]), 200)}")
        self.say(f"Newest decisions, from {self.path(log)} (~{log.tokens:,} tokens: search it, don't read it through)"
                 if log.tokens > 8000 else f"Newest decisions, from {self.path(log)}", lines)

    def trust(self, reports: list[ck.Report] | str) -> None:
        if isinstance(reports, str):
            self.say("Which notes to trust", [f"- Not checked: {reports}. Treat what notes say about code as unverified."])
            return
        self.reports = {r.note: r for r in reports}
        bad = [r for r in reports if r.state in (ck.CHANGED, ck.BROKEN) and not ck.mechanically_benign(r)]
        edited = [r.note for r in reports if r.reasons == [ck.EDITED] and r not in bad]
        checked = sum(r.state in (ck.FRESH, ck.CHANGED, ck.BROKEN) for r in reports)
        dated = sum(r.state == ck.SNAPSHOT for r in reports)
        unchecked = stp.unchecked(self.repo, self.vault_rel)
        never = f" `asbuilt stamp --all` binds those that name something ({len(unchecked)})." if unchecked else ""
        if not checked:
            self.say("Which notes to trust", ["- No note is bound to code, so nothing checks what they say about it." + never])
            return
        found = [r.note for r in reports if r.state == ck.FRESH and r.stamp and r.stamp.reason == st.FOUND]
        lines = [f"- {_n(checked - len(bad) - len(found), 'note')} checked against the code since it last changed"
                 + (f"; for these {len(bad)}, code they name has changed, so read the code instead:" if bad else ".")]
        lines += [f"  - {l}" for l in af.summary_lines(bad)[:8]] + ([f"  - … and {len(bad) - 8} more (`asbuilt verify`)"] if len(bad) > 8 else [])
        if found:
            lines.append(f"- {_n(len(found), 'note')} bound as found, and never checked by anybody: " + cut(", ".join(found), 200))
        if edited:
            lines.append(f"- Edited since they were last checked: {cut(', '.join(edited), 200)}")
        said = st.load(self.vault)
        often = sorted(((n, r.note) for r in reports if r.state != ck.SNAPSHOT and r.note in self.notes
                        and (n := st.acked(said.for_note(r.note), st.note_hash(self.notes[r.note].text))) >= MANY_ACKS), reverse=True)
        if often:
            lines.append(f"- Acked {MANY_ACKS} times or more since anyone edited them, so read their general claims with care: "
                         + ", ".join(f"{note} ({n})" for n, note in often[:6]))
        rest = len(self.notes) - checked - dated
        if dated:
            lines.append(f"- {_n(dated, 'dated record')} of what was true then.")
        if rest > 0:
            lines.append(f"- {rest} not bound to code, so nothing checks {'them' if rest > 1 else 'it'}." + never)
        self.say("Which notes to trust", lines)

    def _line(self, note: Note, why: str = "") -> str:
        r = getattr(self, "reports", {}).get(note.rel)
        flag = f" **{r.state.upper()}**" if r and r.state in (ck.CHANGED, ck.BROKEN) and not ck.mechanically_benign(r) else ""
        size = f"~{note.tokens:,} tokens" + (": read the part you need" if note.tokens > 8000 else "")
        return f"- `{self.path(note)}` ({size}){flag}" + (f" [{why}]" if why else "") + (f": {cut(note.summary, 170)}" if note.summary else "")

    def linked(self, text: str) -> list[Note]:
        """The notes a text links to, in order: `[[Note]]`, `[[Folder/Note|shown]]`, `[shown](Note.md)`."""
        by_name = {}
        for n in self.notes.values():
            by_name.setdefault(n.title.lower(), n)
            by_name[n.rel.removesuffix(".md").lower()] = n
        out = []
        for m in re.finditer(r"\[\[([^\]|#]+)[^\]]*\]\]|\]\(([^)#\s]+?)(?:\.md)?(?:#[^)]*)?\)", text):
            n = by_name.get((m[1] or m[2]).strip().replace("%20", " ").removeprefix("./").lower())
            if n and n not in out:
                out.append(n)
        return out

    def _dated(self, n: Note) -> bool:
        return config.is_snapshot(self.repo, n.rel, n.text)

    def reading(self) -> None:
        lines, seen = [], set()
        for n in self.matching() if self.about else []:
            seen.add(n.rel)
            lines.append(self._line(n))
        if self.about:
            self.say(f"Read for: {' '.join(self.about)}", lines or ["- No note's title, summary, headings or bindings match."])
            return
        s = find(self.home.text, READING) if self.home else None
        for n in [n for n in self.linked("\n".join(s.lines)) if n is not self.home and not DECISIONS.fullmatch(n.title)][:5] if s else []:
            seen.add(n.rel)
            lines.append(self._line(n))
        # What the code has been doing lately, by the notes bound to it.
        prefix, hits = f"{self.vault_rel}/", {}
        lately = set(self.git("-c", "core.quotePath=false", "log", "-15", "--first-parent", "-m", "--name-only", "--format=")) | set(gitx.changed_files(self.repo))
        for doc, target in drift_io.lock(self.repo):
            path = target.split("#", 1)[0]
            if doc.startswith(prefix) and path in lately:
                hits.setdefault(doc[len(prefix):], set()).add(path)
        for rel, files in sorted(hits.items(), key=lambda x: (-len(x[1]), x[0])):
            n = self.notes.get(rel)
            if n and rel not in seen and not DECISIONS.fullmatch(n.title) and not self._dated(n) and n is not self.home and len(lines) < 8:
                lines.append(self._line(n, f"{len(files)} of its files changed lately"))
        self.say("Read next, as far as the task needs", lines)

    def matching(self, limit: int = 6) -> list[Note]:
        """Notes about the task: bound to a path it names, or using its words in the title, summary or headings."""
        words = {w.lower() for a in self.about for w in re.findall(r"[A-Za-z][\w-]{2,}", a)}
        prefix, score = f"{self.vault_rel}/", {}
        for doc, target in drift_io.lock(self.repo):
            path, _, sym = target.partition("#")
            for a in self.about:
                if doc.startswith(prefix) and (path == a.strip("./") or path.startswith(a.strip("./") + "/") or sym and sym in re.findall(r"[\w.]+", a)):
                    score[doc[len(prefix):]] = score.get(doc[len(prefix):], 0) + 5
        for n in self.notes.values():
            heads = " ".join(s.title for s in sections(n.text)).lower()
            points = sum(4 * (w in n.title.lower()) + 2 * (w in n.summary.lower()) + (w in heads) for w in words)
            if points:
                score[n.rel] = score.get(n.rel, 0) + points
        ranked = sorted(score, key=lambda r: (self._dated(self.notes[r]) if r in self.notes else True, -score[r], r))
        return [self.notes[r] for r in ranked if r in self.notes][:limit]

    def upkeep(self) -> None:
        if self.home and (w := len(self.home.text.split())) > HOME_MAX_WORDS:
            self.say("Upkeep", [f"- {_too_long(self.path(self.home), w)}"])

    def render(self) -> str:
        def check() -> list[ck.Report] | str:
            try:
                reports = af.verify(self.repo, self.vault_rel)
            except (af.CannotVerify, drift_io.DriftError) as e:
                return str(e)
            return af.check_failed(reports) or reports
        self._seen = []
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
        self.upkeep()
        self.out.append("Look things up in the vault as you need them; `asbuilt brief <words or paths>` finds the notes about a task.")
        return "\n".join(self.out)


def _too_long(path: str, words: int) -> str:
    return (f"{path} is {words:,} words, more than a fresh agent should have to read first. Move what is finished to a "
            "session log, and keep the status to what is true now.")


def grown(repo: Path, snap: Path, vault_rel: str, notes: list[str]) -> list[str]:
    """A line for a home note that this commit takes past what an agent should read first: said once."""
    out = []
    for note in notes:
        if "/" in note or Path(note).stem.lower() not in HOMES:
            continue
        now = len((snap / vault_rel / note).read_text(encoding="utf-8").split())
        was = len((gitx.blob_at(repo, "HEAD", f"{vault_rel}/{note}") or "").split())
        if was <= HOME_MAX_WORDS < now:
            out.append(_too_long(f"{vault_rel}/{note}", now))
    return out


def brief(repo: str | Path, vault_rel: str, about: list[str] | None = None) -> str:
    if not (Path(repo) / vault_rel).is_dir():
        raise af.CannotVerify(f"there is no vault at {vault_rel}")
    return Brief(Path(repo), vault_rel, about).render()
