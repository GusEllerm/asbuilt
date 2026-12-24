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

# Made on Python 3.12. If one changes, every note that names such code reads as changed after an upgrade:
# add a new scheme (a new tag) instead of changing what `py3:` means. `py2:` was the same hash, of only the
# first definition of a name: stamps from 0.2 to 0.4 have it.
GOLDEN = {
    "f": "py2:52eb6c0bc9c018d6", "generic": "py2:acd12e98ff927b1f", "C": "py2:de696f0d9f4a3234",
    "C.m": "py2:2505b826b587f4ff", "C.a": "py2:41e258e8f287943d", "C.b": "py2:6bc252b8348654bf",
    "LONG": "py2:18fa61eadfccf145",
}


@pytest.mark.parametrize("name", GOLDEN)
def test_hashes_do_not_depend_on_the_python(name):
    assert astdiff.member_hash(SOURCE, name) == GOLDEN[name].replace("py2:", "py3:") == astdiff.current_tag(GOLDEN[name])
    assert astdiff.member_matches(GOLDEN[name], SOURCE, name)


def test_stamps_made_on_python_3_15_by_earlier_versions_still_match():
    # 0.2.0 to 0.2.2 on 3.15 wrote `is_lazy=0` into every import, so `f` hashed differently there
    old = "py2:f2af4b53ef0ec130"  # what 0.2.2 made on 3.15
    assert old != astdiff.member_hash(SOURCE, "f") and astdiff.member_matches(old, SOURCE, "f")
    assert not astdiff.member_matches(old, SOURCE.replace("x: int = 3", "x: int = 4"), "f")


def test_our_dump_prints_what_this_pythons_ast_dump_prints():
    import sys
    py = {14: 13}.get(sys.version_info[1], sys.version_info[1])
    for tree in (ast.parse(SOURCE), ast.parse(open(python.__file__).read()), ast.parse(open(__file__).read())):
        assert python._dump_0_1(tree, py) == ast.dump(tree)


# Hashes livedocs 0.1's function made on Python 3.12, 3.13 and 3.15: a stamp holds one of them, and the
# tool may since have been reinstalled under another Python.
MADE_BY_0_1 = {
    "f": ("1546e01ebf59ac1d", "735981154dfbd100", "6ae35faa8f42a3f8"),
    "C": ("de696f0d9f4a3234", "de696f0d9f4a3234", "72978ac9827dc3dd"),
    "LONG": ("18fa61eadfccf145", "18fa61eadfccf145", "18fa61eadfccf145"),
}


@pytest.mark.parametrize("name", MADE_BY_0_1)
def test_0_1_hashes_are_read_whichever_python_made_them(name):
    for h in MADE_BY_0_1[name]:
        assert astdiff.member_matches(h, SOURCE, name)
    assert not astdiff.member_matches(h, SOURCE.replace("a: int = 1", "a: int = 2").replace("x: int = 3", "x: int = 4").replace("type: x", "type: y"), name)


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
    python._member_hash(SOURCE, "f", "0.1 on 3.13")
    assert ast.dump(python._tree(SOURCE)) == before
