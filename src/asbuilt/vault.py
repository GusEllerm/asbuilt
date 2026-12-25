"""What the notes of a vault say, read from their text alone: sections, entries, dates and links, and which note is the home note,
the decision log or a session log.

Nothing here asks git, reads code or knows a record. Whoever has that hands it in, like the age of each line (`Ages`). A vault needs
no setting for any of this, because it goes by the names that vaults have. Where a vault uses others, `memory` in config.json
says so (`MemoryConfig`), and then only what it says counts: a note that isn't there is missing, and no other stands in for it.
"""

from __future__ import annotations

import datetime as dt
import functools
import math
import posixpath
import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from itertools import takewhile
from pathlib import Path
from typing import NamedTuple

from .config import MemoryConfig, in_hidden
from .mentions import frontmatter_end

USUAL = MemoryConfig()  # nothing set: everything goes by the names below
HOMES = ("home", "start here", "index", "readme", "status")
HOME_MAX_WORDS = USUAL.home_max_words  # longer, and a fresh agent spends its first call on history; three adopters' were at 4,000-6,000
HOME, DECISION_LOG, SESSIONS, TEMPLATES = "Home.md", "Decision Log.md", "Sessions", "Templates"  # what `new-vault` calls them
STATUS = re.compile(r"\bstatus\b|where (things|we) (are|stand)", re.I)
READING = re.compile(r"\breading order\b|\bread (first|next)\b|start here", re.I)
OPEN = re.compile(r"\b(open|proposed|awaiting|undecided|questions?|should (be )?review(ed)?)\b", re.I)
NEXT = re.compile(r"\b(next|open|left|remaining|todo|hand-?over)\b", re.I)
UP_NEXT = re.compile(r"\W*(what['’]s )?(next|to ?do|remaining)\b(?!\.\w)", re.I)  # how a status entry about it begins; not Next.js
DECISIONS = re.compile(r"decisions?( log)?", re.I)
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"( {0,3}|\s*(?:[-*+]|\d{1,9}[.)])\s+)(`{3,}|~{3,})(.*)")  # also right behind the mark of a list item
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+|^\||^#{2,6}\s")
_ROW_DATE = re.compile(r"[\W_]*(?:[A-Za-z]{0,6}[-.]?\d{1,4}[a-z]?[\W_]+)?(\d{4}-\d{2}-\d{2})\b")  # what a row opens with: `D4 (2026-11-03): …`
_CELL_DATE = re.compile(r"(?:^|— )[*_~]*(\d{4}-\d{2}-\d{2})\b")

# Words of a task that say nothing about which note it needs.
_COMMON = frozenset("a add an and are as at be by can do does fix for from how if in into is it its make need new of on or our "
                    "should so that the their them then there this to use uses was we what when where which why will with you your".split())

Ages = dict[int, tuple[float, str]]  # line → when it was written, and by which commit ("": by none yet)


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
        return described(lines[:end]) or first_paragraph(lines[end:])

    @property
    def summary(self) -> str:
        """The frontmatter's `summary`, else the first sentence of prose."""
        lines = self.text.split("\n")
        end = frontmatter_end(lines)
        return described(lines[:end]) or re.split(r"(?<=[.!?])\s", first_paragraph(lines[end:]))[0]


def described(head: list[str]) -> str:
    """The frontmatter's `summary` or `description`: on the key's line, on the indented lines below it, or both."""
    for i, l in enumerate(head):
        if m := re.match(r"(?:summary|description):\s*(?:[|>][-+\d]*\s*$)?(.*)", l):
            below = takewhile(lambda x: x.startswith((" ", "\t")) or not x.strip(), head[i + 1:])
            text = " ".join(x.strip() for x in (m[1], *below) if x.strip())
            if text := re.sub(r"^([\"'])(.*)\1$", r"\2", text):
                return text
    return ""


def first_paragraph(lines: list[str]) -> str:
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


# --- sections, and the entries in them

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


def find_all(text: str, pattern: re.Pattern[str]) -> list[Section]:
    """The sections with such a heading and something in them."""
    # An H1 holds the whole note, so it is never "the status section" of anything else.
    return [s for s in sections(text) if s.level > 1 and pattern.search(s.title) and any(l.strip() for l in s.lines)]


def find(text: str, pattern: re.Pattern[str]) -> Section | None:
    return next(iter(find_all(text, pattern)), None)


class Item(NamedTuple):
    """A paragraph, bullet, table row or heading, on lines `start` to `end`."""
    start: int
    end: int
    text: str

    def written(self, ages: Ages) -> tuple[float, str] | None:
        """When its newest line was, and by which commit; None where that isn't known."""
        return max((ages[n] for n in range(self.start, self.end + 1) if n in ages), key=lambda a: (a[0], not a[1]), default=None)


def items(lines: list[str], first: int) -> list[Item]:
    """`first`: the number of the first of these lines."""
    out: list[Item] = []
    new = True
    for i, l in enumerate(lines, first):
        if not l.strip() or re.match(r"^\|[\s:|-]+\|?$", l):  # blank, or a table's ruler
            if l.strip() and out:
                out.pop()  # the row above it is the header
            new = True
            continue
        if new or _ITEM.match(l) and (not l.startswith(("  ", "\t")) or UP_NEXT.match(plain(l))):
            out.append(Item(i, i, l.strip()))
        else:
            out[-1] = Item(out[-1].start, i, out[-1].text + " " + l.strip())
        new = False
    return out


def plain(item: str) -> str:
    if item.startswith("|"):
        item = " — ".join(c.strip() for c in re.split(r"(?<!\\)\|", item) if c.strip())
    return re.sub(r"^\s*(?:[-*+]|\d+[.)]|#{1,6})\s+", "", item)


def entries(s: Section, ages: Ages, room: int = 1700, each: int = 420) -> tuple[list[str], int]:
    """Of a status: what says what is next, then the newest, until the space is used. They come in the note's own order, with how many
    were left out."""
    def latest(some: list[Item]) -> list[Item]:
        return sorted(some, key=lambda i: -(i.written(ages) or (0,))[0])
    every, coming, under = items(s.lines, s.start + 1), [], False
    for i in every:
        if i.text.startswith("#"):
            under = bool(UP_NEXT.match(plain(i.text)))
        if under or UP_NEXT.match(plain(i.text)):
            coming.append(i)
    first = latest(coming)[:3]
    ranked = first + [i for i in latest(every) if i not in first]
    shown = fit([plain(i.text) for i in ranked], room, each)
    return [text for _, text in sorted(zip(ranked, shown))], len(every) - len(shown)


# --- a decision log

def own_date(item: str) -> tuple[str, str]:
    """The date that a row of a list carries ("" if none), and its text without it."""
    text = plain(item)
    m = DATE.search(text) if item.startswith("#") else _CELL_DATE.search(text) if item.startswith("|") else _ROW_DATE.match(text)
    if not m:
        return "", text
    day = DATE.search(text, m.start()) or m  # the other two patterns are this one, with what may stand before it
    before, after = text[:day.start()].strip(" *_~—–:,-(["), text[day.end():].lstrip(" *_~—–:,-)]")
    if after.count("**") % 2:
        after = "**" + after  # the date was in the bold part
    return day[0], f"{before}: {after}" if before and after else before or after


def rows(some: list[Item]) -> list[tuple[str, str, Item]]:
    """A log's entries: (its own date, its text, where). A heading is one if it has a date, or is under a
    heading that is only a date; such a heading dates what is right below it. Among more rows that carry a
    date, a dated heading is only the title of a section."""
    out = []
    alone = 0  # rows with a date of their own
    under, depth, below = "", 0, False
    for i in some:
        day, text = own_date(i.text)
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
            alone += bool(day and not i.text.startswith("#") and own_date(i.text)[0])
    listed = [r for r in out if not r[2].text.startswith("#")]
    return listed if alone > len(out) - len(listed) else out


def day_of(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def newest(some: list[tuple[str, str, Item]], ages: Callable[[], Ages]) -> list[tuple[str, str]]:
    """(date, text), newest first: by the dates the rows carry, or by those of their lines if none does. Rows of one day
    are in the order of the list, whichever way that runs."""
    if any(day for day, _, _ in some):
        out = [(day, text) for day, text, _ in some if day]
    else:
        out = [(day_of(w[0]), text) for _, text, i in some if (w := i.written(ages()))]
    if out and out[0][0] <= out[-1][0]:
        out.reverse()
    return sorted(out, key=lambda r: r[0], reverse=True)


class Waiting(NamedTuple):
    """A section of what is still to be decided."""
    title: str
    total: int
    latest: tuple[str, str] | None  # its date and its text, where a date is known
    day: str  # the newest date in it or its heading ("": none)


def decisions(text: str, ages: Callable[[], Ages]) -> tuple[list[tuple[str, str]], list[Waiting]]:
    """What a decision log says was decided, as (date, text), and what waits; the newest of each first. `ages` is asked only where the
    rows carry no dates: on a long log git takes a while to say."""
    lines = text.split("\n")
    head = frontmatter_end(lines)
    is_open = find_all(text, OPEN)

    def inside(some: list[Section], i: Item) -> bool:
        return any(s.start <= i.start <= s.end for s in some)

    waiting = [s for s in is_open if not DATE.search(s.title)]
    listed = rows([i for i in items(lines[head:], head + 1) if not inside(waiting, i)])
    begin = {r[2].start for r in listed}  # a dated heading is one of them, or it is a section's
    waiting = [s for s in is_open if s in waiting or s.start not in begin]
    made = newest([r for r in listed if not inside(waiting, r[2])], ages)
    still = []
    for s in waiting:
        some = [i for i in items(s.lines, s.start + 1) if _ITEM.match(i.text) and "~~" not in i.text[:30]]  # struck through: settled
        if some:
            last = next(iter(newest([(*own_date(i.text), i) for i in some], ages)), None)
            still.append(Waiting(s.title, len(some), last, max([*DATE.findall(s.title), *([last[0]] if last else [])], default="")))
    return made, sorted(still, key=lambda w: w.day, reverse=True)


# --- text for somebody who has little room

def tidy(text: str) -> str:
    text = re.sub(r"\[\[([^\]|#\\]+)[^\]]*\]\]", r"[[\1]]", text)  # a link's section and alias cost more than they say here
    return re.sub(r"\s+", " ", text).strip()


def cut(text: str, chars: int) -> str:
    text = tidy(text)
    return text if len(text) <= chars else text[:chars].rsplit(" ", 1)[0].rstrip(",;:. ") + " …"


def fit(texts: list[str], room: int, each: int) -> list[str]:
    """As many of these, from the first, as `room` characters hold: `each` at most for one, or more where the
    others leave room."""
    texts, sizes = [tidy(t) for t in texts], []
    for t in texts:
        if room < 100:
            break
        sizes.append(min(len(t), each, room))
        room -= sizes[-1]
    for i, size in enumerate(sizes):
        sizes[i] += (more := min(len(texts[i]) - size, room))
        room -= more
    return [cut(t, size) for t, size in zip(texts, sizes)]


# --- which note is what

def path(p: str) -> str:
    """A path in the vault in the one way to write it: `./Log/` is `Log`. A Mac may keep a name in another Unicode form than the
    one that it was typed in."""
    return unicodedata.normalize("NFC", posixpath.normpath(p))


def _under(folder: str, rel: str) -> bool:
    return path(rel).startswith(path(folder) + "/")


def is_home(note_rel: str, memory: MemoryConfig = USUAL) -> bool:
    rel = path(note_rel)
    if memory.home is not None:
        return rel == path(memory.home)
    return "/" not in rel and Path(rel).suffix == ".md" and Path(rel).stem.lower() in HOMES


def usual_home(rels: Iterable[str]) -> str | None:
    """The home note among these, by its name alone: `Home.md` before `Start Here.md`."""
    return min(filter(is_home, rels), key=lambda r: HOMES.index(Path(r).stem.lower()), default=None)


def is_decision_log(rel: str, memory: MemoryConfig = USUAL) -> bool:
    if memory.decision_log is not None:
        return path(rel) == path(memory.decision_log)
    return Path(rel).suffix == ".md" and bool(DECISIONS.fullmatch(Path(rel).stem))


def is_session_log(rel: str, memory: MemoryConfig = USUAL) -> bool:
    """Not the note about their folder, and nothing that is something else. A path may come from another branch, so this doesn't count on
    `Vault.load` to have left the hidden ones and the templates out."""
    p = Path(rel)
    if p.suffix != ".md" or p.stem == p.parent.name:
        return False
    if in_hidden(rel) or is_home(rel, memory) or is_decision_log(rel, memory) or is_template(rel, memory):
        return False
    return "session" in p.parent.as_posix().lower() if memory.sessions_dir is None else _under(memory.sessions_dir, rel)


def is_template(rel: str, memory: MemoryConfig = USUAL) -> bool:
    return f"{TEMPLATES}/" in rel if memory.templates_dir is None else _under(memory.templates_dir, rel)


def is_folder_note(n: Note, memory: MemoryConfig = USUAL) -> bool:
    """`Sessions/Sessions.md`, and any other that only says what its folder is."""
    of_logs = "session" in n.title.lower() if memory.sessions_dir is None else _under(memory.sessions_dir, n.rel)
    return Path(n.rel).parent.name == n.title and (n.tokens < 100 or of_logs)


@dataclass(frozen=True)
class Vault:
    """The notes of a vault, by their path in it, without the templates and what is in hidden folders."""

    notes: dict[str, Note]
    memory: MemoryConfig = USUAL
    templates: tuple[str, ...] = ()  # those that were left out, by their path

    @classmethod
    def load(cls, folder: Path, memory: MemoryConfig = USUAL) -> Vault:
        out, templates = {}, []
        for p in sorted(folder.rglob("*.md")):
            rel = p.relative_to(folder).as_posix()
            if in_hidden(rel):
                continue
            if is_template(rel, memory):
                templates.append(rel)
            else:
                try:
                    out[rel] = Note(rel, p.read_text(encoding="utf-8", errors="replace"))
                except OSError:  # a link to nothing, or a folder with such a name
                    pass
        return cls(out, memory, tuple(templates))

    @functools.cached_property
    def home(self) -> Note | None:
        """The one that the settings name, else the one with a home note's name, else the first at the top that has a status."""
        if self.memory.home is not None:
            return next((n for n in self.notes.values() if is_home(n.rel, self.memory)), None)
        if named := usual_home(self.notes):
            return self.notes[named]
        return next((n for n in self.notes.values() if "/" not in n.rel and find(n.text, STATUS)), None)

    @functools.cached_property
    def decision_log(self) -> Note | None:
        """The one that the settings name, else the one nearest the top."""
        return min((n for n in self.notes.values() if is_decision_log(n.rel, self.memory)), key=lambda n: (n.rel.count("/"), n.rel), default=None)

    @functools.cached_property
    def session_logs(self) -> list[Note]:
        return [n for n in self.notes.values() if is_session_log(n.rel, self.memory)]

    @property
    def missing(self) -> dict[str, str]:
        """Settings that lead to no note here, with their paths. Without a word about it, a misspelt one is a vault without a status."""
        m = self.memory
        there = {"home": (m.home, self.home), "decision_log": (m.decision_log, self.decision_log),
                 "sessions_dir": (m.sessions_dir, any(_under(m.sessions_dir, r) for r in self.notes) if m.sessions_dir else None),  # maybe no log yet
                 "templates_dir": (m.templates_dir, self.templates)}
        return {f"memory.{key}": said for key, (said, found) in there.items() if said is not None and not found}


def linked(text: str, notes: Iterable[Note]) -> list[Note]:
    """Those of the notes that a text links to, in order: `[[Note]]`, `[[Folder/Note|shown]]`, `[shown](Note.md)`."""
    def name(text: str) -> str:
        return unicodedata.normalize("NFC", text).lower()

    by_name: dict[str, Note] = {}
    for n in notes:
        by_name.setdefault(name(n.title), n)
        by_name[name(n.rel.removesuffix(".md"))] = n
    out: list[Note] = []
    for m in re.finditer(r"\[\[([^\]|#\\]+)[^\]]*\]\]|\]\(([^)#\s]+?)(?:\.md)?(?:#[^)]*)?\)", text):
        to = by_name.get(name((m[1] or m[2]).strip().replace("%20", " ").removeprefix("./")))
        if to and to not in out:
            out.append(to)
    return out


# --- which notes a task needs

def words(text: str) -> set[str]:
    """`sessionExpiry`, `session_expiry` and "Sessions: expiry" have the same words."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", unicodedata.normalize("NFC", text)).lower()
    return {w.removesuffix("s") if len(w) > 3 else w for w in re.findall(r"[^\W_]{2,}", text) if w not in _COMMON}


def scores(task: str, notes: Iterable[Note]) -> dict[str, int]:
    """How much each note uses the task's words, in its title, summary or headings; those that don't aren't in it."""
    wanted = words(task)
    out: dict[str, int] = {}
    for n in notes:
        for points, text in ((4, n.title), (2, n.summary), (1, " ".join(s.title for s in sections(n.text)))):
            there = words(text)
            hits = sum(w in there or len(w) > 3 and any(x.startswith(w) for x in there) for w in wanted)  # `expire`: `expired`
            if hits:
                out[n.rel] = out.get(n.rel, 0) + points * hits
    return out


class SectionHit(NamedTuple):
    """A note that a task needs, by the section of it that says most about the task."""
    note: Note
    heading: str  # "" for what stands above the first one
    line: int  # of the heading
    score: float


def _tags(head: list[str]) -> str:
    """The frontmatter's `tags`, on the key's line or in the list below it."""
    for i, l in enumerate(head):
        if m := re.match(r"tags:(.*)", l):
            return " ".join((m[1], *takewhile(lambda x: re.match(r"\s*-\s|\s+\S", x), head[i + 1:])))
    return ""


def _chunks(note: Note) -> Iterator[tuple[str, int, str]]:
    """Each heading with its line and what is right below it, up to the next one of any level; first what stands above them all, if
    anything does, with what the frontmatter says of the note. A `#` in a code block is no heading: the block ends at a line with the same
    marks, as many or more."""
    lines = note.text.split("\n")
    end = frontmatter_end(lines)
    name = note.rel.removesuffix(".md")
    heading, start, fence, in_item = "", 1, "", False
    text = [name, described(lines[:end]), _tags(lines[:end])]
    for i, l in enumerate(lines[end:], end + 1):
        m = _FENCE.match(l.lstrip() if in_item else l)  # what is in an item is indented, by as much as its mark is wide
        if m and fence:
            if m[2].startswith(fence) and not m[1].strip() and not m[3].strip():
                fence, in_item = "", False
        elif m and (m[2][0] == "~" or "`" not in m[3]):  # else it is code in a line of text
            fence, in_item = m[2], bool(m[1].strip())
        elif not fence and (m := _HEADING.match(l)):
            if heading or any(t.strip() for t in text[1:]):  # with the note's name alone it would be the shortest section that has it
                yield heading, start, "\n".join(text)
            heading, start, text = m[2], i, [name, m[2]]
            continue
        text.append(l)
    yield heading, start, "\n".join(text)


def title_line(note: Note) -> int:
    """The line of a note's own title, if it opens with one; else 0."""
    line = next((line for heading, line, _ in _chunks(note) if heading), 0)
    return line if line and note.text.split("\n")[line - 1].startswith("# ") else 0


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 4 and word.endswith("ed"):
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _terms(text: str) -> list[str]:
    """The words of a text as `rank_sections` counts them, each as often as it is there."""
    return [_stem(w) for w in re.findall(r"[^\W_]{2,}", unicodedata.normalize("NFC", text).lower()) if w not in _COMMON]


def rank_sections(task: str, notes: Iterable[Note]) -> list[SectionHit]:
    """The notes that use the task's words anywhere, best first, each by its best section (BM25 with the usual k1 of 1.2 and b of 0.75).
    A word counts for more the fewer sections have it, and for less in a long section."""
    asked = [*dict.fromkeys(_terms(task))]  # in their order: a sum of floats in the order of a set differs from run to run
    if not asked:
        return []
    found = [(n, heading, line, _terms(text)) for n in notes for heading, line, text in _chunks(n)]
    mean = sum(len(terms) for *_, terms in found) / max(len(found), 1)
    if not mean:
        return []
    counts = [[terms.count(w) for w in asked] for *_, terms in found]
    have = [sum(1 for c in counts if c[k]) for k in range(len(asked))]
    weight = [math.log(1 + (len(found) - h + 0.5) / (h + 0.5)) for h in have]
    best: dict[str, SectionHit] = {}
    for (n, heading, line, terms), count in zip(found, counts):
        norm = 1.2 * (1 - 0.75 + 0.75 * len(terms) / mean)
        score = sum(w * c * 2.2 / (c + norm) for w, c in zip(weight, count) if c)
        if score > 0 and (n.rel not in best or score > best[n.rel].score):
            best[n.rel] = SectionHit(n, heading, line, score)
    return sorted(best.values(), key=lambda h: (-h.score, h.note.rel, h.line))
