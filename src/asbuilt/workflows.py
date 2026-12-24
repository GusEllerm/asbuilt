"""GitHub workflows whose only change is which versions of the same actions they use.

A path to a workflow binds the whole file, so until 0.5.1 every Dependabot pull request asked about each note that names one
and held up what waits for `verify`. Such a change goes through without a question, unless the note speaks of versions. That
is read from the note's words, and a doubt counts as a yes: a question too many costs a minute, one too few the promise.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

FILE = re.compile(r"(.*/)?(\.github/workflows/[^/]+|action)\.ya?ml")
_VERSION, _SHA = r"[vV]?\d+(?:\.\d+)*(?:[-+][\w.]+)?", r"[0-9a-f]{40}"
# `- uses: actions/checkout@v4`, or pinned: `uses: actions/checkout@3d3c42e…  # v7.0.1`
_USES = re.compile(rf"""(\s*(?:-\s+)?uses:\s*["']?)([\w.-]+/[\w./-]+)@(?:({_SHA})|({_VERSION}))(["']?)(?:\s+#\s*({_VERSION}))?\s*""")

_WORDS = (r"versions?|majors?|minors?|upgrad\w*|downgrad\w*|updat\w*|bump\w*|pin(?:s|ned|ning)?|latest|newer|newest|older|oldest|old|outdated|"
          r"behind|frozen|deprecated|(?:held|holds?|kept|keeps?|stays?|stuck) (?:at|back|on|to|with|below)")
_GENERAL = re.compile(rf"\b(?:{_WORDS})\b", re.I)  # about the actions in general
_SPECIFIC = re.compile(rf"\b(?:{_WORDS}|releases?|tags?|major|sha|commit|below|above|until|since)\b", re.I)  # next to an action's name
# What stays true, because a commit stays a commit and a version in a comment stays one.
_FORM = re.compile(r"\bpinned (?:to|by|at) (?:an? |the |its |their )?(?:full |exact )?(?:commit|sha|hash|digest)s?(?: sha| hash)?\b"
                   r"|\bversions? (?:is |are |given |written |noted )?in (?:an? |the )?comments?\b", re.I)
_ACTIONS = re.compile(r"(?<![\w-])(?<!github )actions?(?![\w-]|/)", re.I)
_CLAUSE = re.compile(r"(;|[.!?](?=\s))")
_BULLET = re.compile(r"(\s*)(?:[-*+]|\d+[.)])\s+")
_DATED = re.compile(r"\w+:\s*[\"']?\d{4}-\d\d-\d\d")  # in the frontmatter: `updated: 2026-12-23` is about the note


def only_versions(path: str, was: str, now: str, text: str) -> str | None:
    """What changed, if it is only which versions of the same actions a workflow uses, and `text`, a note's, doesn't
    speak of versions. A commit stays a commit, and a version a version: `@main` is something else, and so is another
    repository's workflow (`uses: org/repo/.github/workflows/x.yml@v1`)."""
    a, b = was.splitlines(), now.splitlines()
    if not FILE.fullmatch(path) or len(a) != len(b):
        return None
    out = []
    for i, (x, y) in enumerate(zip(a, b)):
        if x == y:
            continue
        old, new = _USES.fullmatch(x), _USES.fullmatch(y)
        if not old or not new or old.group(1, 2, 5) != new.group(1, 2, 5) or bool(old[3]) != bool(new[3]) or bool(old[6]) != bool(new[6]) \
                or FILE.fullmatch(old[2]) or _in_block_text(a, i):
            return None
        versions = [*filter(None, old.group(4, 6) + new.group(4, 6))]
        if _speaks_of(text, old[2], versions, [*filter(None, (old[3], new[3]))]):
            return None
        said = [m[6] or m[4] or m[3][:12] for m in (old, new)]
        out.append(f"{old[2]} " + " → ".join(said if said[0] != said[1] else [f"{s} ({m[3][:7]})" for s, m in zip(said, (old, new)) if m[3]] or said))
    return ", ".join(dict.fromkeys(out)) or None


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


def _speaks_of(text: str, action: str, versions: list[str], commits: list[str]) -> bool:
    """Whether a note says something that other versions of `action` could make wrong: one of them (`v5`, or `v5.1`
    where one is v5), a commit, or, where it names the action, a number like theirs or a word about versions. Where it is
    about the actions in general, such a word is enough."""
    if any(c[:7] in text.lower() for c in commits):
        return True
    end = r"(?:[-+][\w.]+)?(?!\w|\.\d)"
    majors = {re.match(r"\d+", v.lstrip("vV"))[0] for v in versions}
    # A commit without its version could be any.
    number = "|".join(rf"{m}(?:\.\d+)*" for m in sorted(majors)) or r"\d+(?:\.\d+)*"
    if re.search(rf"(?<![A-Za-z0-9.])v(?:{number}){end}", text, re.I) \
            or any("." in v and re.search(rf"(?<![\w.]){re.escape(v.lstrip('vV'))}{end}", text) for v in versions):
        return True
    named = re.compile(rf"(?<![\w-]){re.escape(action.split('/')[1])}(?![\w-])", re.I)
    for above, piece in _in_context(text):
        said = f"{above}\n{piece}"
        if named.search(said) and (_SPECIFIC.search(_FORM.sub("", said)) or re.search(rf"(?<![\w.])(?:{number}){end}", said)):
            return True
        if _general(_FORM.sub("", above), _FORM.sub("", piece)):
            return True
    return False


def _general(above: str, piece: str) -> bool:
    """Whether a piece of a note, under `above`, has a word about versions where it is about the actions in general: in the
    same clause, or in the sentence after it ("Each action matters. Don't upgrade them")."""
    if _ACTIONS.search(above) and _GENERAL.search(f"{above}\n{piece}") or _ACTIONS.search(piece) and _GENERAL.search(above):
        return True
    parts = _CLAUSE.split(piece)  # clause, what ends it, clause, …
    return any(_ACTIONS.search(c) and _GENERAL.search(" ".join([c, *(parts[i + 2:i + 3] if parts[i + 1:i + 2] != [";"] else [])]))
               for i, c in enumerate(parts) if i % 2 == 0)


def _pieces(text: str) -> list[list]:
    """A note's headings, bullets, table rows, code blocks and paragraphs: [kind, depth, text]."""
    out: list[list] = []
    going: list | None = None  # what the next line goes on with
    fenced = front = False
    for i, line in enumerate(text.splitlines()):
        fence = line.lstrip().startswith(("```", "~~~"))
        if line.rstrip() == "---" and (i == 0 or front):
            front, going = not front, None
        elif front and _DATED.match(line):
            pass
        elif fence and not fenced:
            fenced, going = True, ["", len(line) - len(line.lstrip()), line]
            out.append(going)
        elif fenced:
            fenced = not fence
            going[2] += "\n" + line
        elif not line.strip():
            going = None
        elif m := re.match(r"(#{1,6})\s", line):
            out.append(["#", len(m[1]), line])
            going = None
        elif line.lstrip().startswith("|"):
            out.append(["|", 0, line])
            going = None
        elif m := _BULLET.match(line):
            going = ["-", len(m[1]), line]
            out.append(going)
        elif going:
            going[2] += "\n" + line
        else:
            going = ["", len(line) - len(line.lstrip()), line]
            out.append(going)
    return out


def _in_context(text: str) -> Iterator[tuple[str, str]]:
    """What each piece of a note stands under, and the piece: the headings, the bullets it is part of, the sentence
    that introduces a list or a table, a table's first row."""
    headings: list[tuple[int, str]] = []
    bullets: list[tuple[int, str]] = []
    lead = table = ""
    for kind, depth, said in _pieces(text):
        table = (table or said) if kind == "|" else ""
        if kind == "#":
            headings, bullets, lead = [h for h in headings if h[0] < depth], [], ""
        elif kind != "|":
            bullets = [b for b in bullets if b[0] < depth]
            lead = "" if kind == "" and not bullets else lead
        yield "\n".join([*(h for _, h in headings), lead, *(b for _, b in bullets), table]), said
        if kind == "#":
            headings.append((depth, said))
        elif kind == "-":
            bullets.append((depth, said))
        elif kind == "" and not bullets and said.rstrip().endswith(":"):
            lead = said
