"""GitHub workflows whose only change is which versions of the same actions they use.

A path to a workflow binds the whole file, so every Dependabot pull request asks about each note that names one, and holds up
what waits for `verify`. A project can let such a change through (`"action_versions": "pass"`). It is the project that says so,
because a note can speak of versions in more ways than a rule can read: three tries at one let ordinary sentences through. What
is left of it can be said in a line: a note that writes one of the versions out is still asked about.
"""

from __future__ import annotations

import re

FILE = re.compile(r"(.*/)?(\.github/workflows/[^/]+|action)\.ya?ml")
_VERSION, _SHA = r"[vV]?\d+(?:\.\d+)*(?:[-+][\w.]+)?", r"[0-9a-f]{40}"
# `- uses: actions/checkout@v4`, or pinned: `uses: actions/checkout@3d3c42e…  # v7.0.1`
_USES = re.compile(rf"""(\s*(?:-\s+)?uses:\s*["']?)([\w.-]+/[\w./-]+)@(?:({_SHA})|({_VERSION}))(["']?)(?:\s+#\s*({_VERSION}))?\s*""")


def _changes(path: str, was: str, now: str) -> list[tuple[re.Match[str], re.Match[str]]] | None:
    """The `uses:` lines that differ, before and after, if nothing else does and each uses the same action as it did. A
    commit stays a commit, and a version a version: `@main` is something else, and so is another repository's workflow
    (`uses: org/repo/.github/workflows/x.yml@v1`)."""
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
        out.append((old, new))
    return out


def only_versions(path: str, was: str, now: str) -> str | None:
    """What changed (`actions/checkout v4 → v5`), if it is only which versions of the same actions a workflow uses."""
    out = []
    for old, new in _changes(path, was, now) or ():
        said = [m[6] or m[4] or m[3][:12] for m in (old, new)]
        out.append(f"{old[2]} " + " → ".join(said if said[0] != said[1] else [f"{s} ({m[3][:7]})" for s, m in zip(said, (old, new)) if m[3]] or said))
    return ", ".join(dict.fromkeys(out)) or None


def writes_one(text: str, path: str, was: str, now: str) -> bool:
    """Whether a note writes out one of the versions that changed (`v5`, or `v5.1` where one is v5), or a commit."""
    return any(_writes(text, [*filter(None, old.group(4, 6) + new.group(4, 6))], [*filter(None, (old[3], new[3]))])
               for old, new in _changes(path, was, now) or ())


def _in_block_text(lines: list[str], i: int) -> bool:
    """Whether line `i` is part of a `run: |` block: there it is a script's text, not a step."""
    def indent(l: str) -> int:
        return len(l) - len(l.lstrip())

    at = indent(lines[i])
    for l in reversed(lines[:i]):
        if l.strip() and indent(l) < at:
            at = indent(l)
            if re.search(r"(^|[\s:-])[|>][+-]?\d*[+-]?\s*(#.*)?$", l):
                return True
    return False


def _writes(text: str, versions: list[str], commits: list[str]) -> bool:
    if any(c[:7] in text.lower() for c in commits):
        return True
    end = r"(?:[-+][\w.]+)?(?![A-Za-z0-9]|\.\d)"
    majors = {m[0] for v in versions if (m := re.match(r"\d+", v.lstrip("vV")))}
    # A commit without its version could be any.
    number = "|".join(rf"{m}(?:\.\d+)*" for m in sorted(majors)) or r"\d+(?:\.\d+)*"
    return re.search(rf"(?<![A-Za-z0-9.])v(?:{number}){end}", text, re.I) is not None \
        or any("." in v and re.search(rf"(?<![A-Za-z0-9.]){re.escape(v.lstrip('vV'))}{end}", text) for v in versions)
