"""How the package hangs together, read from its source: which module may use which, and that each keeps to what the others offer.

An import counts wherever it is written: at the top, in a function, or for types only. One that was moved into a function to get around a
circle is still a circle.
"""

import ast
import graphlib
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

import asbuilt

# From the bottom up. A module uses what is below it, and in a layer that says so its own layer as well.
LAYERS = [
    ("primitives", True, "config gitx mentions workflows writer"),
    ("vault", False, "vault"),
    ("languages", True, "langs langs.base langs.configkeys langs.python langs.typescript astdiff"),
    ("records", True, "drift_io stamps staged workspace"),
    ("names", False, "symbols"),
    ("where code went", False, "moves"),
    ("what a note binds", False, "planner"),
    ("one note", False, "arrivals checker stamp"),  # none of these three needs another
    ("many notes", False, "audit"),
    ("commands", True, "brief scaffold ack coverage render install githook signatures cli hooks hooks.pre_commit hooks.read_gate hooks.session_start hooks.stop_heads_up"),
]
RANK = {f"asbuilt.{m}": i for i, (_, _, ms) in enumerate(LAYERS) for m in ms.split()}
ANYBODYS = {"_replace", "_asdict", "_fields", "_make", "_exit"}  # documented for everybody's use: those of a namedtuple, and `os._exit`
AT_HOME = {("asbuilt.stamps", "all_stamps._lines")}  # a class's own module, which asks an object of it


def _package():
    """Every module of asbuilt with its source: `asbuilt.langs.base`."""
    root = Path(asbuilt.__file__).parent
    return {".".join(("asbuilt", *f.relative_to(root).with_suffix("").parts)).removesuffix(".__init__"): f.read_text(encoding="utf-8")
            for f in sorted(root.rglob("*.py"))}


def _imported(name, tree, modules):
    """The modules of the package that this one imports, each with the names it has them under here; and what it takes out of them."""
    package = name if any(m.startswith(name + ".") for m in modules) else name.rpartition(".")[0]
    aliases, taken = {}, []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                for m in (x for x in modules if a.name == x or a.name.startswith(x + ".")):
                    aliases.setdefault(m, set()).add(a.asname or a.name)
        elif isinstance(node, ast.ImportFrom):
            start = importlib.util.resolve_name("." * node.level + (node.module or ""), package) if node.level else node.module
            for a in node.names:
                if (whole := f"{start}.{a.name}") in modules:
                    aliases.setdefault(whole, set()).add(a.asname or a.name)
                elif start in modules:
                    aliases.setdefault(start, set())
                    taken.append((start, a.name))
    return aliases, taken


def _imports(sources):
    return {name: set(_imported(name, ast.parse(text), sources)[0]) - {name} for name, text in sources.items()}


def _circle(sources):
    try:
        graphlib.TopologicalSorter(_imports(sources)).prepare()
    except graphlib.CycleError as e:
        return e.args[1]


def _wrong_way(sources, rank=RANK):
    """Imports of something above, or beside where that isn't allowed. The package itself has only the version, for whoever wants it."""
    return sorted((a, b) for a, uses in _imports(sources).items() for b in uses - {"asbuilt"}
                  if a == "asbuilt" or rank[b] > rank[a] or rank[b] == rank[a] and not LAYERS[rank[a]][1])


def _private(name):
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _reached_into(sources):
    """Private names of one module that another one uses: imported, or asked of anything but the object that asks. What an object is
    can't be read from the source, so one that a module made itself is no exception, but for those in AT_HOME."""
    out = []
    for name, text in sources.items():
        tree = ast.parse(text)
        out += [(name, f"{m}.{x}") for m, x in _imported(name, tree, sources)[1] if _private(x) or x == "*"]
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and _private(n.attr) and n.attr not in ANYBODYS and ast.unparse(n.value) not in ("self", "cls") \
                    and (name, ast.unparse(n)) not in AT_HOME:
                out.append((name, ast.unparse(n)))
            if isinstance(n, ast.Call) and ast.unparse(n.func).rpartition(".")[2] in ("getattr", "setattr", "hasattr", "delattr") and len(n.args) > 1 \
                    and isinstance(n.args[1], ast.Constant) and _private(str(n.args[1].value)):
                out.append((name, ast.unparse(n)))
    return sorted(out)


def _by_name(sources):
    """Modules that import something by a name which they put together, where nothing here can see it."""
    return {name for name, text in sources.items() for n in ast.walk(ast.parse(text))
            if isinstance(n, ast.Call) and ast.unparse(n.func).rpartition(".")[2] in ("import_module", "__import__")}


@pytest.mark.unit
def test_no_module_imports_itself_by_way_of_others():
    assert _circle(_package()) is None


@pytest.mark.unit
def test_every_module_has_its_layer_and_uses_only_what_is_below():
    sources = _package()
    assert sources.keys() - {"asbuilt"} == RANK.keys(), "a new module needs a place in LAYERS"
    assert _wrong_way(sources) == []


@pytest.mark.unit
def test_a_vault_is_read_without_git_records_or_code():
    """The layer below has `gitx` in it, too."""
    assert _imports(_package())["asbuilt.vault"] - {"asbuilt"} == {"asbuilt.config", "asbuilt.mentions"}


@pytest.mark.unit
def test_no_module_uses_what_another_keeps_to_itself():
    assert _reached_into(_package()) == []


@pytest.mark.unit
def test_only_the_hooks_are_imported_by_name():
    """`asbuilt hook <name>`. Those are at the top, where nothing can import them the wrong way round."""
    assert _by_name(_package()) == {"asbuilt.cli"}


@pytest.mark.unit
@pytest.mark.parametrize("written", [
    "from . import moves", "from .moves import moves", "import asbuilt.moves", "from asbuilt import moves as m",
    "def f():\n    from .moves import moves", "if TYPE_CHECKING:\n    from .moves import CodeView",
])
def test_these_find_an_import_wherever_and_however_it_is_written(written):
    sources = {"asbuilt": "", "asbuilt.moves": "from . import symbols", "asbuilt.symbols": "", "asbuilt.hooks": "", "asbuilt.hooks.x": ""}
    assert _circle(sources) is None and _wrong_way(sources) == []
    sources["asbuilt.symbols"] = written
    assert set(_circle(sources)) == {"asbuilt.moves", "asbuilt.symbols"} and _wrong_way(sources) == [("asbuilt.symbols", "asbuilt.moves")]
    beside = {"asbuilt": "", "asbuilt.stamp": "from . import checker", "asbuilt.checker": "", "asbuilt.gitx": "from . import config", "asbuilt.config": ""}
    assert _circle(beside) is None and _wrong_way(beside) == [("asbuilt.stamp", "asbuilt.checker")]
    assert _imports(sources | {"asbuilt.hooks.x": "from .. import symbols\nfrom . import y"})["asbuilt.hooks.x"] == {"asbuilt.symbols", "asbuilt.hooks"}


@pytest.mark.unit
@pytest.mark.parametrize("written, found", [
    ("from .b import _x", ["asbuilt.b._x"]),
    ("from . import b as c\ndef f():\n    return c._x()", ["c._x"]),
    ("import asbuilt.b\nasbuilt.b._x", ["asbuilt.b._x"]),
    ("from .b import B\nB()._x", ["B()._x"]),
    ("from . import b\ngetattr(b, '_x')", ["getattr(b, '_x')"]),
    ("from . import b\nclass C:\n    def _x(self): ...\nb._x", ["b._x"]),
    ("from . import b\ndef f():\n    return hasattr(b, '_x')", ["hasattr(b, '_x')"]),
    ("import builtins\nfrom . import b\nbuiltins.getattr(b, '_x')", ["builtins.getattr(b, '_x')"]),
    ("from .b import *", ["asbuilt.b.*"]),
    ("from . import c\nc.b._x", ["c.b._x"]),
    ("from .b import B\nclass C:\n    def __init__(self, b: B):\n        self._x = b._x\n        self.b, self._y = b, self._x\n"
     "    def z(self):\n        return self.b._y", ["b._x", "self.b._y"]),  # its own have the same names
    ("class C:\n    def _y(self):\n        self._x = self._y\n    @classmethod\n    def z(cls):\n        return cls._y", []),
    ("from . import __version__\nx._replace(a=1)", []),
])
def test_these_find_a_private_name_however_it_is_reached(written, found):
    assert _reached_into({"asbuilt": "", "asbuilt.a": written, "asbuilt.b": "", "asbuilt.c": "from . import b"}) == [("asbuilt.a", x) for x in found]


def test_little_is_loaded_when_there_is_nothing_to_do(repo):
    """git runs the gate for every commit, also one that changes nothing here."""
    slow = ("tree_sitter", *(f"asbuilt.{m}" for m in "langs symbols moves planner arrivals checker stamp audit".split()))
    look = "import sys\nfrom asbuilt import cli\ntry:\n    rc = cli.main(sys.argv[1:])\nexcept SystemExit as e:\n    rc = e.code\n" \
           f"print(rc, [m for m in {slow} if m in sys.modules])"
    for command, given in ((["--version"], ""), (["hook", "pre-commit"], ""), (["hook", "session-start"], '{"source": "resume"}')):
        out = subprocess.run([sys.executable, "-c", look, *command], cwd=repo, input=given, capture_output=True, text=True, check=True).stdout
        assert out.splitlines()[-1] == "0 []", command
