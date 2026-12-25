"""Member hashes are the same on every Python asbuilt supports (P32, P38). CI runs this file on each."""

import ast

import pytest

from asbuilt import astdiff
from asbuilt.langs import python

pytestmark = pytest.mark.unit

SOURCE = '''
import os
from a.b import c as d


@deco(x=1, *args)
@other[int, "s"].attr
async def f(a, /, b: int = -1, *args, c, d=(1, 2), **kw) -> dict[str, int]:
    """Doc."""
    import json
    from pkg.mod import name as other, more
    global G
    if a:
        "a string that opens a block"
        x: int = 3
    with open(a) as fh, b:
        pass
    try:
        y = [i async for i in b if i]
    except* (ValueError, OSError) as e:
        raise e from None
    match a:
        case {"k": [1, *rest], **others} if rest:
            return f"{a!r:>{b}} and {c['d']}"
        case Point(x=0) | None:
            return lambda q, *r: (yield)
    return a[1:2, ::3], b"x", 1j, ..., u"u"


def generic[T: int, *Ts, **P](x: T) -> T:
    return x


class C(Base, metaclass=M):
    """Doc."""
    a: int = 1
    b = c = {"x": 1, **y}

    def m(self): ...

    class Inner: ...


type Alias[T] = list[T]
LONG = """
engine:
  type: x
"""
'''

# Names with more than one definition: a note that names one names them all.
SEVERAL = '''
def _g():
    return 1


@property
def _g():
    return 2


class D:
    a = [1]
    a += [2]
    b = a


class D(D):
    """Again."""

    def m(self):
        return 3

    m = staticmethod(m)


N = 1
N += 1
if N:
    def _g(x=0): ...
'''

# Made by 0.5.1 on Python 3.12. If one changes, every note that names such code reads as changed after an upgrade:
# add a new scheme (a new tag) instead of changing what `py3:` means.
GOLDEN = [
    (SOURCE, "f", "py3:52eb6c0bc9c018d6"), (SOURCE, "generic", "py3:acd12e98ff927b1f"), (SOURCE, "C", "py3:de696f0d9f4a3234"),
    (SOURCE, "C.m", "py3:2505b826b587f4ff"), (SOURCE, "C.a", "py3:41e258e8f287943d"), (SOURCE, "C.b", "py3:6bc252b8348654bf"),
    (SOURCE, "LONG", "py3:18fa61eadfccf145"),
    (SEVERAL, "_g", "py3:fa8afb93adbdb51a"), (SEVERAL, "D", "py3:4e437a779012a2a6"), (SEVERAL, "D.a", "py3:139580862d77f239"),
    (SEVERAL, "D.m", "py3:05d69149c3536b27"), (SEVERAL, "N", "py3:7586552999bcad0c"),
]


@pytest.mark.parametrize("source, name, h", GOLDEN, ids=[name for _, name, _ in GOLDEN])
def test_hashes_do_not_depend_on_the_python(source, name, h):
    assert astdiff.member_hash(source, name) == h
    assert astdiff.member_matches(h, source, name)


def test_a_field_that_a_later_python_adds_changes_no_hash():
    """3.15 has `is_lazy` in every import. 0.2.0 to 0.2.2 wrote its 0 into the hash there, and notes read as changed after an upgrade."""
    node = ast.parse("import json").body[0]
    as_it_is = python._stable_dump(node)
    node._fields = (*[f for f in node._fields if f != "is_lazy"], "is_lazy")
    for unset in (0, None):
        node.is_lazy = unset
        assert python._stable_dump(node) == as_it_is == "Import(names=[alias(name='json')])"
    node.is_lazy = 1  # which is another program
    assert python._stable_dump(node) != as_it_is


def test_a_lazy_import_is_a_change():
    lazy = SOURCE.replace("    import json", "    lazy import json")
    try:
        ast.parse(lazy)
    except SyntaxError:
        pytest.skip("no lazy imports in this Python, or not inside a function")
    assert astdiff.member_hash(lazy, "f") != astdiff.member_hash(SOURCE, "f")


def test_parsed_files_are_shared_and_never_modified():
    before = ast.dump(python._tree(SOURCE))
    changed = SOURCE.replace("x: int = 3", "x: int = 4")
    assert astdiff.classify(SOURCE, changed, "f").kind == astdiff.BODY
    assert astdiff.classify(SOURCE, SOURCE.replace("Doc.", "Docs."), "f").kind == astdiff.COMMENT_ONLY
    python._member_hash(SOURCE, "f")
    assert ast.dump(python._tree(SOURCE)) == before
