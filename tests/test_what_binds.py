"""What a mention claims: a config file by its keys (P42), a name in several files (P43), a name that
the code doesn't have yet (P44)."""

import json
import shutil
import subprocess
import time

import pytest

from asbuilt import arrivals, astdiff, checker as ck, cli, coverage, drift_io, gitx, langs, planner, stamp as stp, stamps as st, symbols as sy, workflows
from asbuilt.langs import configkeys, python
from asbuilt.hooks import pre_commit
from asbuilt.workspace import Workspace
from _helpers import V, _commit, _git, _note, _state, _sub, _targets, _verify


def _versions_pass(r):
    (r / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "action_versions": "pass"}')


@pytest.fixture
def config(repo):
    (repo / "package.json").write_text('{\n  "version": "1",\n  "scripts": {"test:unit": "vitest", "build": "vite"}\n}\n')
    (repo / "service").mkdir()
    (repo / "service/package.json").write_text('{"version": "9"}\n')
    (repo / "pyproject.toml").write_text('[project]\nname = "x"\nrequires-python = ">=3.12"\nreleased = 2026-01-01\n')
    (repo / "data.json").write_text('{"limits": {"max": 3}}\n')
    return repo


def test_a_path_to_a_config_file_says_that_it_exists(config, capsys):
    _note(config, "See `package.json` and `pyproject.toml`.")
    _commit(config)
    assert _targets(config) == {"package.json", "pyproject.toml"}  # not service/package.json
    _sub(config, "package.json", '"1"', '"2"')
    _sub(config, "pyproject.toml", '"x"', '"y"')
    _commit(config)
    assert _verify() == 0
    _git(config, "rm", "-q", "package.json")
    _commit(config, blocked=True)
    assert "package.json: no longer found" in capsys.readouterr().out


@pytest.mark.parametrize("mention, file, a, b", [
    ("package.json#scripts.test:unit", "package.json", "vitest", "jest"),
    ("pyproject.toml#project.requires-python", "pyproject.toml", "3.12", "3.13"),
    ("pyproject.toml#project.released", "pyproject.toml", "2026-01-01", "2026-01-02"),
    ("data.json#limits.max", "data.json", "3", "4"),
])
def test_a_key_is_asked_about_when_its_value_changes(config, mention, file, a, b):
    _note(config, f"See `{mention}`.")
    _commit(config)
    assert _targets(config) == {file}
    before = (config / file).read_text()
    (config / file).write_text(before.replace("{", '{"other": 1, ', 1) if file.endswith("json") else before + "other = 1\n")
    _commit(config)
    _sub(config, file, a, b)
    _commit(config, blocked=True)


def test_a_star_binds_the_whole_file(config):
    _note(config, "Everything in `package.json#*` matters, and `src/pkg/a.py#*` too.")
    _commit(config)
    assert _targets(config) == {"package.json", "src/pkg/a.py"}
    _sub(config, "package.json", '"1"', '"2"')
    _commit(config, blocked=True)
    _git(config, "reset", "-q", "--hard")
    _sub(config, "src/pkg/a.py", "return y", "return y + 1")
    _commit(config, blocked=True)


def test_the_rule_holds_for_stamps_made_before_it(config):
    """0.3 stamps bound `package.json` whole; nobody has to rebind for the change to count."""
    _note(config, "See `package.json`.")
    _commit(config)
    assert st.load(config / V).latest("N.md").bindings["package.json"].qualnames == [""]
    _sub(config, "package.json", '"1"', '"2"')
    assert _state(config, "N.md").state == ck.FRESH
    _sub(config, ".asbuilt/config.json", "}", ', "path_anchors": "file"}')
    assert _state(config, "N.md").state == ck.CHANGED


@pytest.mark.unit
def test_toml_keys():
    src = '[project]\nname = "x"\n\n[tool.uv]\ndev = true\n'
    assert ("tool.uv.dev", 5) in configkeys.keys("pyproject.toml", src)
    assert astdiff.member_hash(src, "tool.uv", path="a.toml") != astdiff.member_hash(src.replace("true", "false"), "tool.uv", path="a.toml")
    assert not astdiff.parses("[a", path="a.toml")


# --- names in several files

@pytest.fixture
def twice(repo):
    (repo / "src/pkg/b.py").write_text("def run():\n    return 1\n")
    (repo / "src/pkg/c.py").write_text("def run():\n    return 2\n\n\ndef only():\n    return 3\n")
    return repo


def test_a_name_in_several_files_binds_nothing_and_says_so(twice, capsys):
    _note(twice, "It calls `run()`, then `only()`.")
    _commit(twice)
    assert _targets(twice) == {"src/pkg/c.py#only"}
    out = capsys.readouterr().out
    assert "N.md: a name is defined in several files" in out
    assert "line 3 `run()`: `src/pkg/b.py#run`, `src/pkg/c.py#run`" in out
    row = next(r for r in coverage.coverage(twice, V) if r.note == "N.md")
    assert (row.anchored, row.dangling) == (1, []) and "`src/pkg/b.py#run`" in row.ambiguous[0]
    assert "defined in several files" in coverage.report([row])
    _sub(twice, f"{V}/N.md", "It calls", "It always calls")
    capsys.readouterr()
    _commit(twice)
    assert "several files" not in capsys.readouterr().out  # said once; coverage keeps listing it


@pytest.mark.parametrize("text", ["In `src/pkg/c.py`, `run()` starts it.", "`c.py`: calls `run()`.", "It calls `src/pkg/c.py#run`."])
def test_the_file_a_note_names_settles_it(twice, text):
    _note(twice, text)
    _commit(twice)
    assert "src/pkg/c.py#run" in _targets(twice) and "src/pkg/b.py#run" not in _targets(twice)


def test_a_name_keeps_its_meaning_when_a_second_one_appears(twice, capsys):
    _note(twice, "Calls `only()`.")
    _commit(twice)
    (twice / "src/pkg/b.py").write_text("def only():\n    return 1\n")
    _commit(twice)
    _sub(twice, f"{V}/N.md", "Calls", "Always calls")
    capsys.readouterr()
    _commit(twice)
    assert _targets(twice) == {"src/pkg/c.py#only"} and "several files" not in capsys.readouterr().out


# --- names that come later

def test_code_that_arrives_is_bound_to_the_notes_that_named_it(repo, capsys):
    _note(repo, "Will call `later()` in `src/pkg/new.py`, next to `foo()`.")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/a.py#foo"}
    capsys.readouterr()
    (repo / "src/pkg/new.py").write_text("def later():\n    return 1\n")
    _commit(repo)
    out = capsys.readouterr().out
    assert "the code these notes already named is here" in out and "N.md (`later()`)" in out
    assert _targets(repo) == {"src/pkg/a.py#foo", "src/pkg/new.py#later"}
    assert st.load(repo / V).latest("N.md").verdict == st.ACK and not st.load(repo / V).latest("N.md").dangling
    _sub(repo, "src/pkg/new.py", "return 1", "return 2")
    _commit(repo, blocked=True)


@pytest.mark.parametrize("edited", [False, True])
def test_an_arrival_does_not_vouch_for_another_change(repo, edited, capsys):
    _note(repo, "Will call `later()`, next to `foo()`.")
    _commit(repo)
    if edited:  # past the gate, so nobody says that it was read against `foo()` as it is now
        _sub(repo, f"{V}/N.md", "Will call", "Is going to call")
        _git(repo, "commit", "-qam", "x", "--no-verify")
    (repo / "src/pkg/new.py").write_text("def later():\n    return 1\n")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo, blocked=True)
    assert '"N" is CHANGED' in capsys.readouterr().out and _targets(repo) == {"src/pkg/a.py#foo"}
    assert cli.main(["ack", "N.md", "A.md", "-m", "fine"]) == 0
    assert _targets(repo) == {"src/pkg/a.py#foo", "src/pkg/new.py#later"}


def test_new_code_nobody_named_stays_on_the_fast_path(repo, monkeypatch):
    monkeypatch.setattr(drift_io, "check_json", lambda r: pytest.fail("drift ran"))
    (repo / "src/pkg/new.py").write_text("def other():\n    return 1\n")
    _commit(repo)


def test_a_note_that_bound_nothing_starts_to(repo):
    _note(repo, "The plan: `later()`.")
    _commit(repo)
    assert _state(repo, "N.md").reasons == ["unbound"]
    _sub(repo, "src/pkg/a.py", "def bar(y):", "def later():\n    return 0\n\n\ndef bar(y):")
    _commit(repo)
    assert _state(repo, "N.md").state == ck.FRESH and _targets(repo) == {"src/pkg/a.py#later"}


# --- an ack of a note that nobody edited changes none of its bindings ---

def _run(n, comment="c1"):
    return f"def run():\n    # {comment}\n    return {n}\n"


def test_an_ack_keeps_every_binding_of_a_note_from_before_the_rule(repo):
    """0.3 bound a name in every file that defines it. The gate's own acks must not take that away."""
    _note(repo, "Calls `run()`, `src/pkg/a.py` and `package.json`.")
    (repo / "package.json").write_text('{"version": "1"}\n')
    for f in "bc":
        (repo / f"src/pkg/{f}.py").write_text(_run(f == "c"))
    _git(repo, "add", "-A")
    ambiguous = stp.stamp(repo, V, "N.md", by="test").stamp
    assert ambiguous.ambiguous == ["run()"] and "run()" not in ambiguous.meant()
    old = {**ambiguous.bindings, "src/pkg/a.py": st.Binding(drift_io.link(repo, f"{V}/N.md", "src/pkg/a.py"), qualnames=[""])}
    for f in "bc":
        t = f"src/pkg/{f}.py#run"
        old[t] = st.Binding(drift_io.link(repo, f"{V}/N.md", t), qualnames=["run"], members={"run": astdiff.member_hash(_run(f == "c"), "run")})
    raws = {t: [["run()" if "run" in t else t, 3]] for t in old}
    st.put(repo / V, st.Stamp(**{**ambiguous.__dict__, "bindings": old, "mentions": raws, "ambiguous": []}))
    _commit(repo)
    _sub(repo, "src/pkg/b.py", "c1", "c2")
    _commit(repo)  # the gate acks the comment
    assert _targets(repo) == set(old) and st.load(repo / V).latest("N.md").verdict == st.ACK
    _sub(repo, "src/pkg/c.py", "True", "False")
    _commit(repo, blocked=True)
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0 and _targets(repo) == set(old)
    _commit(repo)
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"package.json"}  # asked for: the current rules


def test_a_name_keeps_its_file_although_the_note_names_another(twice):
    _note(twice, "`only()` is started by `src/pkg/b.py`.")
    (twice / "src/pkg/c.py").write_text("def only():\n    # c1\n    return 1\n")
    _commit(twice)
    assert _targets(twice) == {"src/pkg/c.py#only"}
    with (twice / "src/pkg/b.py").open("a") as f:
        f.write("\n\ndef only():\n    return 9\n")
    _sub(twice, "src/pkg/c.py", "c1", "c2")
    _commit(twice)
    _note(twice, "`only()` is started by `src/pkg/b.py`, always.")
    _commit(twice)
    assert _targets(twice) == {"src/pkg/c.py#only"}
    _note(twice, "`src/pkg/b.py#only` starts.")  # how a note says otherwise
    _commit(twice)
    assert _targets(twice) == {"src/pkg/b.py#only"}


def test_a_method_keeps_its_name_when_a_function_takes_it(repo):
    (repo / "src/pkg/c.py").write_text("class C:\n    def only(self):\n        # c1\n        return 1\n")
    _note(repo, "Calls `only()`.")
    _commit(repo)
    (repo / "src/pkg/z.py").write_text("def only():\n    return 0\n")
    _sub(repo, "src/pkg/c.py", "c1", "c2")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/c.py#C"}


def test_a_name_goes_with_its_code_and_says_when_it_cannot(repo, capsys):
    _note(repo, "Calls `only()`.")
    (repo / "src/pkg/b.py").write_text("def only():\n    return 1\n")
    _commit(repo)
    (repo / "src/pkg/c.py").write_text("def only():\n    return 2\n")
    _commit(repo)
    _git(repo, "mv", "src/pkg/b.py", "src/pkg/d.py")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/d.py#only"}  # the same code, in another file
    _git(repo, "mv", "src/pkg/d.py", "src/pkg/e.py")
    _sub(repo, "src/pkg/e.py", "1", "3")
    _commit(repo, blocked=True)
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    assert "`src/pkg/c.py#only`, `src/pkg/e.py#only`" in capsys.readouterr().out and _targets(repo) == set()
    _git(repo, "reset", "-q", "--hard")
    _git(repo, "rm", "-q", "src/pkg/c.py", "src/pkg/d.py")
    _commit(repo, blocked=True)
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    assert "nothing checks `only()` (line 3) any more" in capsys.readouterr().out


def test_the_file_at_that_very_path_counts_only_if_it_has_the_name(config):
    _note(config, "See `package.json#deploy` and `utils.py#helper`.")
    (config / "service/package.json").write_text('{"deploy": "a"}\n')
    (config / "src/pkg/utils.py").write_text("def helper():\n    return 1\n")
    _commit(config)
    (config / "utils.py").write_text("print(1)\n")
    _commit(config)
    assert _targets(config) == {"service/package.json", "src/pkg/utils.py#helper"}
    _sub(config, "service/package.json", '"a"', '"b"')
    _commit(config, blocked=True)


@pytest.mark.parametrize("path", [".github/workflows/ci.yml", "./web/style.css"])
def test_a_path_may_start_with_a_dot(repo, path):
    f = repo / path
    f.parent.mkdir(parents=True)
    f.write_text("a: 1\n")
    _note(repo, f"See `{path}`.")
    _commit(repo)
    f.write_text("a: 2\n")
    _commit(repo, blocked=True)


# --- what a file's text can do to its keys ---

def test_keys_in_a_file_that_does_not_parse(config, capsys):
    """Broken, or written for a newer parser (TOML 1.1's inline tables): any change in it may be to the key."""
    _note(config, "See `pyproject.toml#project.name`.")
    _commit(config)
    before = st.load(config / V).latest("N.md").bindings["pyproject.toml"].members
    _sub(config, "pyproject.toml", "[project]", "x = [\n[project]")
    _commit(config, blocked=True)
    assert "can't be parsed" in capsys.readouterr().out
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    _commit(config)
    assert st.load(config / V).latest("N.md").bindings["pyproject.toml"].members == before  # what it said when it could be read
    _sub(config, "pyproject.toml", "x = [\n", "")
    _sub(config, "pyproject.toml", '"x"', '"y"')
    _commit(config, blocked=True)
    assert "project.name" in capsys.readouterr().out


def test_a_key_in_a_file_that_never_parsed_is_still_asked_about(config):
    (config / "broken.toml").write_text('x = [\n[project]\nname = "a"\n')
    _note(config, "See `broken.toml#project.name`.")
    _commit(config)
    _sub(config, "broken.toml", '"a"', '"b"')
    _commit(config, blocked=True)


@pytest.mark.unit
@pytest.mark.parametrize("text, key, differs", [
    ('\ufeff{"version": "1"}', "version", '\ufeff{"version": "2"}'),
    ('{"dependencies": {"lodash.merge": "4", "lodash": "3"}}', "dependencies.lodash.merge", '{"dependencies": {"lodash.merge": "5", "lodash": "3"}}'),
    ('{"pattern": "^[0-9]{1,}$", /* c */ }', "pattern", '{"pattern": "^[0-9]{1}$"}'),
    ('{"max": 3, "rows": [' + ",".join(["1"] * 700_000) + "]}", "max", '{"max": 4, "rows": []}'),  # over 1 MB
], ids=["bom", "dotted", "commas", "big"])
def test_values_are_read_as_they_are(text, key, differs):
    h = astdiff.member_hash(text, key, path="x.json")
    assert h and h != astdiff.member_hash(differs, key, path="x.json")


@pytest.mark.unit
@pytest.mark.parametrize("path, text, keys", [
    ("x.json", "[" * 100_000, []),
    ("x.toml", "[" * 100_000, []),
    ("x.toml", 's = """\n' + "[" * 100_000 + '\n"""\nk = 1\n', [("s", 1), ("k", 4)]),
    ("x.json", "[1, 2]", []),
])
def test_a_line_of_brackets_is_read_at_once(path, text, keys):
    started = time.perf_counter()
    assert configkeys.keys(path, text) == keys
    assert time.perf_counter() - started < 1  # milliseconds; it took four seconds, and four times that for twice the brackets


@pytest.mark.unit
def test_text_nested_too_deep_to_parse_defines_nothing():
    assert not astdiff.parses("[" * 100_000, path="x.json") and not astdiff.parses("x = " + "-" * 60_000 + "1")
    assert python.BACKEND.extract_file("x.py", "x = " + "-" * 60_000 + "1").symbols == () and configkeys.keys("x.json", "[" * 100_000) == []


@pytest.mark.parametrize("cfg", [{"file_anchors": True}, {"path_anchors": "file"}])
def test_a_project_can_ask_for_whole_files(config, cfg):
    (config / ".asbuilt/config.json").write_text(json.dumps({"vault": V, **cfg}))
    _note(config, "See `package.json`.")
    _commit(config)
    _sub(config, "package.json", '"1"', '"2"')
    _commit(config, blocked=True)


@pytest.mark.parametrize("mention", ["package.json#* ", "package.json#*:3"])
def test_a_star_however_it_is_written(config, mention):
    _note(config, f"All of `{mention}`.")
    _commit(config)
    _sub(config, "package.json", '"1"', '"2"')
    _commit(config, blocked=True)


@pytest.mark.parametrize("mention, code, a, b", [
    ("P.level", "class P:\n    @property\n    def level(self):\n        return self._l\n\n    @level.setter\n    def level(self, v):\n        self._l = v\n",
     "= v", "= v * 2"),
    ("over_l()", "from typing import overload\n\n\n@overload\ndef over_l(x: int) -> int: ...\n@overload\ndef over_l(x: str) -> str: ...\ndef over_l(x):\n    return x\n",
     "return x", "return x * 2"),
])
def test_every_definition_of_a_name_counts(repo, mention, code, a, b):
    (repo / "src/pkg/c.py").write_text(code)
    _note(repo, f"See `{mention}`.")
    _commit(repo)
    _sub(repo, "src/pkg/c.py", a, b + "  # changed")
    _commit(repo, blocked=True)
    first, q, now = "py2:" + python._member_hash(code, mention.removesuffix("()")), mention.removesuffix("()"), code.replace(a, b)
    assert astdiff.member_matches(first, now, q, first=True) and not astdiff.member_matches(first, now, q)  # a stamp from before 0.5


# --- more of what may arrive ---

@pytest.mark.parametrize("mention, files, a, b", [
    ("conf/new.json#*", {"conf/new.json": '{"a": 1}\n'}, "1", "2"),
    ("later.py#*", {"later.py": "X = 1\n"}, "1", "2"),
    ("package.json#scripts.lint:fix", {"package.json": '{"scripts": {"lint:fix": "x"}}\n'}, '"x"', '"y"'),
    ("src/widgets", {"src/widgets/index.ts": "export default function W() { return 1 }\n"}, "1", "2"),
    ("<Card />", {"src/ui/c.tsx": "export default function Panel() { return 1 }\n", "src/ui/index.ts": "export { default as Card } from './c';\n"}, "1", "2"),
])
def test_whatever_a_note_named_first_is_checked_from_the_commit_that_adds_it(config, mention, files, a, b, capsys):
    _note(config, f"There will be `{mention}`.")
    _commit(config)
    assert _targets(config) == set()
    for f, text in files.items():
        (config / f).parent.mkdir(parents=True, exist_ok=True)
        (config / f).write_text(text)
    _commit(config)
    assert f"N.md (`{mention}`)" in capsys.readouterr().out
    _sub(config, next(iter(files)), a, b)
    _commit(config, blocked=True)


@pytest.mark.parametrize("path, was, now, mention", [
    ("src/ui/Header.tsx", "const x = 1;\n", "export default function () { return 1 }\n", "<Header />"),
    ("src/ui/Header.tsx", "function Panel() { return 1 }\n", "export default function Panel() { return 1 }\n", "<Header />"),
    ("src/Widgets/index.ts", "const x = 1;\n", "export default class { }\n", "<Widgets />"),
])
def test_a_file_that_gets_a_default_export_brings_the_name_of_the_file(repo, path, was, now, mention, capsys):
    """The file was there before, and the name stands nowhere in its code."""
    (repo / path).parent.mkdir(parents=True)
    (repo / path).write_text(was)
    _note(repo, f"The top is `{mention}`.")
    _commit(repo)
    assert _targets(repo) == set() and mention in st.load(repo / V).latest("N.md").unresolved
    (repo / path).write_text(now)
    _commit(repo)
    assert f"N.md (`{mention}`)" in capsys.readouterr().out and len(_targets(repo)) == 1


def test_only_a_key_that_is_new_in_its_file_settles_a_mention(repo):
    """One that several files have was there before, whatever else changes beside it."""
    for d in "xy":
        (repo / d).mkdir()
        (repo / d / "limits.json").write_text('{"max": 3, "min": 1}\n')
    _note(repo, "See `limits.json#max` and `limits.json#step`.")
    _commit(repo)
    s = st.load(repo / V)
    assert s.latest("N.md").ambiguous == ["limits.json#max"] and s.latest("N.md").unresolved == ["limits.json#step"]

    def waiting(text):
        (repo / "x/limits.json").write_text(text)
        _git(repo, "add", "-A")
        return arrivals.notes(repo, V, ["x/limits.json"], s, drift_io.lock(repo))
    assert waiting('{"max": 4, "min": 2}\n') == {}
    assert waiting('{"max": 4, "min": 1, "step": 1}\n') == {"N.md": ["limits.json#step"]}


@pytest.mark.parametrize("cfg, why", [
    ({}, {"src/a.py": None, "scripts/a.py": "tests, ", "scripts/package.json": "tests, ", "scripts/data.json": None, "docs/x.txt": None, "data.json": None}),
    ({"code_roots": ["scripts"]}, {"src/a.py": "outside the `code_roots`", "scripts/a.py": None, "scripts/package.json": "tests, ", "scripts/data.json": None}),
    ({"ignore_paths": ["scripts/**"]}, {"src/a.py": None, "scripts/a.py": "left out by `ignore_paths`", "scripts/data.json": "left out by `ignore_paths`"}),
])
def test_why_a_file_is_not_read(repo, cfg, why):
    """Data in such a folder is not read for its names anywhere, so its folder is no reason."""
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, **cfg}))
    said = sy.left_out(repo)
    for path, start in why.items():
        assert said(path) is None if start is None else said(path).startswith(start), (path, said(path))


def test_a_plain_word_does_not_bind_by_itself(repo):
    _note(repo, "Returns a `result`, and `foo()`.")
    _commit(repo)
    (repo / "src/pkg/c.py").write_text("def result():\n    return 1\n")
    _sub(repo, "src/pkg/a.py", "# c1", "# c2")
    _commit(repo)  # the gate acks N for the comment, and leaves the word alone
    assert _targets(repo) == {"src/pkg/a.py#foo"}


def test_one_definition_left_settles_a_name(twice, capsys):
    _note(twice, "Calls `run()`.")
    _commit(twice)
    assert _targets(twice) == set() and st.load(twice / V).latest("N.md").ambiguous == ["run()"]
    _git(twice, "rm", "-q", "src/pkg/b.py")
    _commit(twice)
    assert _targets(twice) == {"src/pkg/c.py#run"} and "N.md (`run()`)" in capsys.readouterr().out


def test_a_name_that_arrives_twice_is_ambiguous_and_says_so_once(repo, capsys):
    _note(repo, "Plan: `later()`.")
    _commit(repo)
    for f in "bc":
        (repo / f"src/pkg/{f}.py").write_text("def later():\n    return 1\n")
    _commit(repo)
    assert "Write the one you mean" in capsys.readouterr().out
    _note(repo, "The plan: `later()`.")
    _commit(repo)
    assert "Write the one you mean" not in capsys.readouterr().out


def test_what_a_merge_brings_together_is_said_and_ack_binds_it(repo, capsys):
    main = subprocess.run(["git", "-C", str(repo), "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
    _git(repo, "checkout", "-qb", "code")
    (repo / "src/pkg/n.py").write_text("def later():\n    return 1\n")
    _commit(repo)
    _git(repo, "checkout", "-q", main)
    _note(repo, "Plan: `later()`.")
    _commit(repo)
    _git(repo, "merge", "-q", "--no-ff", "-m", "m", "code")
    capsys.readouterr()
    assert _verify() == 0 and "`asbuilt ack` binds it: N.md (`later()`)" in capsys.readouterr().out
    rows = {r.note: r for r in coverage.coverage(repo, V)}
    assert (rows["N.md"].anchored, rows["N.md"].waiting) == (0, ["later()"])  # what is checked, not what could be
    assert cli.main(["ack"]) == 0 and "N.md (`later()`)" in capsys.readouterr().out
    assert _targets(repo) == {"src/pkg/n.py#later"}
    _commit(repo)
    assert _verify() == 0 and "not checked yet" not in capsys.readouterr().out


def test_finding_arrivals_starts_few_processes_and_parses_only_what_may_matter(repo, monkeypatch):
    _note(repo, "Plan: `later()`.")
    _commit(repo)
    for i in range(30):
        (repo / f"src/pkg/m{i}.py").write_text(f"def f{i}():\n    return {i}\n")
        (repo / f"img{i}.png").write_bytes(b"x")
    _git(repo, "add", "-A")
    runs, parsed, real = [], [], subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: runs.append(a[0]) or real(*a, **k))
    monkeypatch.setattr(python.BACKEND, "extract_file", lambda path, source: parsed.append(path) or langs.ExtractedFile())
    staged = [f"src/pkg/m{i}.py" for i in range(30)] + [f"img{i}.png" for i in range(30)]
    assert arrivals.notes(repo, V, staged, st.load(repo / V), drift_io.lock(repo)) == {} and parsed == [] and len(runs) <= 4


# --- plain words, and `rebind`

def _unbind(repo, word, target):
    """N.md as a version left it that couldn't see the code."""
    p = repo / V / ".asbuilt/stamps.jsonl"
    p.write_text("".join(json.dumps(s | {"bindings": {}, "mentions": {}, "unresolved": [word]} if (s := json.loads(l))["note"] == "N.md" else s) + "\n"
                         for l in p.read_text().splitlines() if l))
    drift_io.unlink(repo, f"{V}/N.md", target)


def test_rebind_leaves_a_word_whose_code_came_after_the_note(repo, capsys):
    """Found moving an adopter: `kind`, a field of its event format, was bound to a variable in a later script."""
    _note(repo, "An event has a `kind`, and `later_helper()` reads it.")
    _commit(repo)
    (repo / "src/pkg/tool.py").write_text("kind = 1\n\n\ndef later_helper():\n    return kind\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    assert cli.main(["rebind"]) == 0
    assert _targets(repo) == {"src/pkg/tool.py#later_helper"}  # a call can only be about code
    capsys.readouterr()
    assert cli.main(["coverage"]) == 0
    out = capsys.readouterr().out
    assert "nothing checks yet" not in out  # `rebind` wouldn't bind it
    assert "code written after the note" in out and "N.md: `kind` → `src/pkg/tool.py#kind`" in out


@pytest.mark.parametrize("move", ["file", "language", "scope"])
def test_rebind_binds_a_word_whose_code_moved_since(repo, move, capsys):
    """The word's code is in another file by now, and it was the name of some code when the note was written."""
    (repo / "src/pkg/tool.py").write_text("def total():\n    return 1\n")
    _note(repo, "The `total` is right.")
    _commit(repo)
    _git(repo, "rm", "-q", "src/pkg/tool.py")
    new, src = {"file": ("src/pkg/sums.py", "def total():\n    return 1 + 0\n"), "language": ("web/sums.ts", "export function total() { return 1; }\n"),
                "scope": ("src/pkg/sums.py", "class Bill:\n    def total(self):\n        return 1\n")}[move]
    (repo / new).parent.mkdir(exist_ok=True)
    (repo / new).write_text(src)
    _unbind(repo, "total", "src/pkg/tool.py#total")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0
    assert {t.split("#")[0] for t in _targets(repo)} == {new} and "written after the note" not in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="ssh-keygen is not installed")
def test_a_signed_history_says_when_a_note_was_written(repo):
    """With `log.showSignature`, git log prints the signature before what was asked for."""
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(repo / ".git/key")], check=True)
    for k, v in (("gpg.format", "ssh"), ("user.signingkey", str(repo / ".git/key.pub")), ("commit.gpgsign", "true"), ("log.showSignature", "true")):
        _git(repo, "config", k, v)
    (repo / "src/pkg/tool.py").write_text("kind = 1\n")
    _note(repo, "An event has a `kind`.")
    _commit(repo)
    _unbind(repo, "kind", "src/pkg/tool.py")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/tool.py"}


def test_rebind_says_what_it_leaves_and_what_it_drops(repo, capsys):
    (repo / "src/pkg/big.ts").write_text("export const a = 1;\n")
    _note(repo, "An event has a `kind`, see `src/pkg/big.ts`.")
    _commit(repo)
    (repo / "src/pkg/tool.py").write_text("kind = 1\n")
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "path_anchors": "default-export"}')
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0
    out = capsys.readouterr().out
    assert "1 word in 1 note is also the name of code written after the note, so nothing binds it" in out
    assert """Nothing checks these any more: a path to a module binds only its default export. Name the code the sentence is about, as `path/to/file#name`:
  N.md: `src/pkg/big.ts` (line 3)
""" in out


def test_rebind_leaves_a_word_that_other_code_had_and_has(repo):
    """`status` was a field of a config file, and still is. That says nothing about the script that came later."""
    (repo / "package.json").write_text('{"extra": {"status": 1}}\n')
    _note(repo, "Every note has a `status`.")
    _commit(repo)
    (repo / "src/pkg/tool.py").write_text("def status():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == set()


def _bind(repo, word, **files):
    """N.md with `word` bound to these too, as the versions did that bound a name in every file that defines it. File (without .py) → name."""
    s = st.load(repo / V).latest("N.md")
    bindings, mentions = dict(s.bindings), dict(s.mentions)
    for f, q in files.items():
        path = f"src/pkg/{f}.py"
        t = f"{path}#{q.split('.')[0]}"
        bindings[t] = st.Binding(drift_io.link(repo, f"{V}/N.md", t), qualnames=[q], members={q: astdiff.member_hash((repo / path).read_text(), q)})
        mentions[t] = [*mentions.get(t, []), [word, 3]]
    st.put(repo / V, st.Stamp(**{**s.__dict__, "bindings": bindings, "mentions": mentions, "stamped": st.now_iso(),
                                 "unresolved": [x for x in s.unresolved if x != word], "ambiguous": []}))


def _past_the_gate(repo, **files):
    for f, text in files.items():
        (repo / f"src/pkg/{f}.py").write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")


FLUSH = "def flush():\n    return 0\n"


def test_a_name_in_several_files_goes_by_the_rules(repo, capsys):
    """A function comes before a method. Nothing says which of the two methods was meant, so that is said."""
    (repo / "src/pkg/tool.py").write_text(STORE)
    _note(repo, "Rows are kept; `flush()` writes them all.")
    _commit(repo)
    _past_the_gate(repo, buf=STORE.replace("Store", "Buf"), log=FLUSH)
    _bind(repo, "flush()", buf="Buf.flush")
    _git(repo, "commit", "-qam", "bound by an old version")
    assert _targets(repo) == {"src/pkg/tool.py#Store", "src/pkg/buf.py#Buf"}
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/log.py#flush"}
    assert "N.md: `flush()` (line 3): src/pkg/log.py, was src/pkg/buf.py, src/pkg/tool.py" in capsys.readouterr().out
    assert cli.main(["rebind"]) == 0 and "rebound 0 notes" in capsys.readouterr().out


STORE = "class Store:\n    def flush(self):\n        return 1\n"


def test_newer_code_does_not_take_a_word_from_the_code_it_is_about(repo, capsys):
    """Found in review: `rebind` dropped the tie, and the next change to `Store.flush` passed."""
    (repo / "src/pkg/tool.py").write_text(STORE)
    _note(repo, "The `Store` keeps rows; `flush` writes them all.")
    _commit(repo)
    was = _targets(repo)
    _past_the_gate(repo, log=FLUSH)
    assert cli.main(["rebind"]) == 0 and _targets(repo) == was
    assert "Nothing checks" not in capsys.readouterr().out
    _git(repo, "commit", "-qam", "rebound", "--allow-empty")
    _sub(repo, "src/pkg/tool.py", "return 1", "return 2")
    _git(repo, "commit", "-qam", "past the gate")
    assert _verify() == 1


@pytest.mark.parametrize("newer", ["class Store(Protocol):\n    def flush(self): ...\n", FLUSH])
def test_a_word_stays_with_the_code_that_an_ack_followed(repo, newer, capsys):
    """Found in review: the class was renamed, and another took its old name. The tie went there, and nobody was told."""
    (repo / "src/pkg/tool.py").write_text(STORE)
    _note(repo, "Rows are kept; `flush` writes them all.")
    _commit(repo)
    renamed = STORE.replace("Store", "FileStore")
    (repo / "src/pkg/tool.py").write_text(renamed)
    _git(repo, "add", "-A")
    assert cli.main(["ack", "N.md", "-m", "only the name"]) == 0
    _git(repo, "commit", "-qm", "renamed")
    assert _targets(repo) == {"src/pkg/tool.py#FileStore"}
    _past_the_gate(repo, tool=newer + "\n\n" + renamed)
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/tool.py#FileStore"}
    assert "rebound 0 notes" in capsys.readouterr().out


def test_a_word_stays_with_code_that_moved_when_a_shim_takes_its_place(repo, capsys):
    code = "def load(p):\n    return p\n"
    (repo / "src/pkg/conf.py").write_text(code)
    _note(repo, "The file is read by `load`.")
    _commit(repo)
    (repo / "src/pkg/conf.py").write_text("")
    (repo / "src/pkg/loader.py").write_text(code)
    _git(repo, "add", "-A")
    assert cli.main(["ack", "N.md", "-m", "moved"]) == 0
    _git(repo, "commit", "-qm", "moved")
    _past_the_gate(repo, conf="from . import loader\n\n\ndef load(p):\n    return loader.load(p)\n")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/loader.py#load"}


def test_a_name_stays_with_a_method_when_the_file_gets_a_function(repo, capsys):
    """By the rules a function comes before a method. Found in review: the tie went there, and nobody was told."""
    method = "class Config:\n    def load_config(self):\n        return 1\n"
    (repo / "src/pkg/conf.py").write_text(method)
    _note(repo, "It starts with `load_config`.")
    _commit(repo)
    _past_the_gate(repo, conf=method + "\n\ndef load_config():\n    return Config().load_config()\n")
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/conf.py#Config"}
    assert "rebound 0 notes" in capsys.readouterr().out


@pytest.mark.parametrize("file, code", [
    ("Card.tsx", 'export const title = "a";\n\nexport interface CardProps {\n  title: string;\n}\n\nexport function Card(p: CardProps) {\n  return <h1>{p.title}</h1>;\n}\n'),
    ("Card.mjs", 'export const title = "a";\n\nexport const CardProps = {\n  title: 1,\n};\n'),
    ("Card.astro", '---\nconst title = "a";\ninterface CardProps {\n  title: string;\n}\n---\n<h1>{title}</h1>\n'),
])
def test_a_constant_stays_bound_next_to_a_member_of_its_name(repo, file, code):
    """Found in review: names in such a file share one target, and `rebind` kept the member alone. The constant's next change passed."""
    (repo / "src" / file).write_text(code)
    _note(repo, "The page is called by `title`; a card takes `CardProps.title`.")
    _commit(repo)
    names = lambda: {q for b in st.load(repo / V).latest("N.md").bindings.values() for q in b.qualnames}
    assert names() == {"title", "CardProps.title"}
    assert cli.main(["rebind"]) == 0 and names() == {"title", "CardProps.title"}
    _git(repo, "commit", "-qam", "rebound", "--allow-empty")
    _sub(repo, f"src/{file}", '"a"', '"b"')
    _commit(repo, blocked=True)


@pytest.mark.parametrize("mention", ["load", "load()"])
def test_a_word_that_the_rules_read_as_a_file_now(repo, mention, capsys):
    """Found in review: with more Python in the note, `load` is the file `load.py` by the rules. It was dropped as "too short"."""
    (repo / "src/load.ts").write_text("export function load() {\n  return 1;\n}\n")
    (repo / "src/pkg/more.py").write_text("".join(f"def {n}():\n    return 1\n\n\n" for n in ("one", "two", "three")))
    _note(repo, f"It starts with `{mention}`.")
    _commit(repo)
    _note(repo, f"It starts with `{mention}`. Then come `foo()`, `one()`, `two()` and `three()`.")
    _commit(repo)
    assert "src/load.ts#load" in _targets(repo)
    _past_the_gate(repo, load="x = 1\n")
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0
    assert "src/load.ts#load" in _targets(repo) and "Nothing checks" not in capsys.readouterr().out


def test_a_name_does_not_go_along_with_other_code_that_moves(repo, capsys):
    """Found in review: `parse_it` moved to a file with a `reload`, and `reload()` went with it. Nobody was told."""
    (repo / "src/pkg/a1.py").write_text("class A:\n    def reload(self):\n        return 1\n")
    (repo / "src/pkg/b1.py").write_text("def parse_it():\n    return 1\n")
    _note(repo, "First `reload()`, then `parse_it()`.")
    _commit(repo)
    _past_the_gate(repo, b1="", c1="def parse_it():\n    return 1\n\n\ndef reload():\n    return 2\n")
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/c1.py#parse_it", "src/pkg/a1.py#A"}


def test_a_constant_named_like_its_file_stays_bound(repo):
    (repo / "lib").mkdir()
    (repo / "lib/theme.tsx").write_text("export const theme = 1;\n")
    _note(repo, "Colours come from `theme`, in `theme.tsx`.")
    _commit(repo)
    _git(repo, "mv", "lib/theme.tsx", "src/theme.tsx")
    assert cli.main(["ack", "N.md", "-m", "moved"]) == 0
    _commit(repo)
    assert _targets(repo) == {"src/theme.tsx"}
    _past_the_gate(repo, hooks="def theme():\n    return 1\n")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/theme.tsx"}


def test_a_dropped_path_whose_file_is_there_is_not_called_missing(repo, capsys):
    (repo / "src/big.ts").write_text("export const a = 1;\n")
    _note(repo, "Settings are in `src/big.ts`.")
    _commit(repo)
    (repo / "src/big.ts").write_text("export const a = 1;\n" + "// x\n" * 700)
    _git(repo, "commit", "-qam", "past the gate")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == set()
    assert st.load(repo / V).latest("N.md").dangling == []
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and "rebound 0 notes" in capsys.readouterr().out


@pytest.mark.parametrize("mention, old, new", [
    ("flush()", STORE, FLUSH),
    ("Point", "from collections import namedtuple\n\nPoint = namedtuple('Point', 'x y')\n", "class Point:\n    x = 1\n"),
])
def test_a_name_stays_when_several_other_files_define_it_too(repo, mention, old, new, capsys):
    """Found in review: `rebind` dropped the tie, with one more in a count, and the next change to the code passed."""
    (repo / "src/pkg/tool.py").write_text(old)
    _note(repo, f"`{mention}` is used, and so is `foo()`.")
    _commit(repo)
    _past_the_gate(repo, log=new, net=new)
    was = _targets(repo)
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo) == was and any("tool.py" in t for t in was)
    assert "rebound 0 notes" in capsys.readouterr().out


def test_a_path_whose_code_moved_is_told_so(repo, capsys):
    """Found in review: it said to write `src/pkg/tool.py#Store.flush` with its class, and with its path."""
    (repo / "src/pkg/tool.py").write_text(STORE)
    _note(repo, "Rows are written by `src/pkg/tool.py#Store.flush`.")
    _commit(repo)
    _git(repo, "mv", "src/pkg/tool.py", "src/pkg/store.py")
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    out = capsys.readouterr().out
    assert "because the code it named is gone. Correct the note" in out and "short name" not in out and "no longer says" not in out
    assert st.load(repo / V).latest("N.md").dangling == ["src/pkg/tool.py#Store.flush"]


@pytest.mark.parametrize("newer", ["export function middleware() {\n  return 2;\n}\n", "function gate() {}\nexport { gate as middleware };\n"])
@pytest.mark.parametrize("older", ["const handler = { a: 1 };\nexport default handler;\n", "const inner = { a: 1 };\nexport { inner as middleware };\n"])
def test_a_word_for_a_default_export_or_an_alias_stays(repo, older, newer, capsys):
    (repo / "src/middleware.ts").write_text(older)
    _note(repo, "Every request goes through the `middleware`.")
    _commit(repo)
    was = _targets(repo)
    (repo / "src/admin").mkdir()
    (repo / "src/admin/gate.ts").write_text(newer)
    _past_the_gate(repo)
    capsys.readouterr()
    assert was and cli.main(["rebind"]) == 0 and _targets(repo) == was
    assert "Nothing checks" not in capsys.readouterr().out


def test_a_dropped_file_name_gets_its_real_reason(repo, capsys):
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "path_anchors": "file"}')
    (repo / "src/pkg/server.py").write_text("x = 1\n")
    _note(repo, "Requests go to the `server`.")
    _commit(repo)
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault"}')
    _git(repo, "commit", "-qam", "settings")
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo) == set()
    assert "Nothing checks these any more: by itself it is only the name of a file (src/pkg/server.py), which binds nothing." in capsys.readouterr().out


def test_a_word_for_a_function_and_its_alias_stays_with_both(repo):
    """Found in review: `rebind` kept the function alone, and the next change to what is exported passed."""
    (repo / "src/entry.ts").write_text("function handler(x) {\n  return x + 1;\n}\nfunction traced(x) {\n  return handler(x) * 2;\n}\nexport { traced as handler };\n")
    _note(repo, "Every request goes to the `handler`.")
    _commit(repo)
    assert _targets(repo) == {"src/entry.ts#handler", "src/entry.ts#traced"}
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/entry.ts#handler", "src/entry.ts#traced"}
    _sub(repo, "src/entry.ts", "* 2", "* 3")
    _commit(repo, blocked=True)


@pytest.mark.parametrize("file, code, mention, newer", [
    ("ui/Header.tsx", "const Inner = { a: 1 };\nexport default Inner;\n", "Header", "export function Header() {\n  return 1;\n}\n"),
    ("status.ts", "export default function handler() {\n  return 1;\n}\n", "status()", "export function status() {\n  return 2;\n}\n"),
    ("status.ts", "export default function handler() {\n  return 1;\n}\n", "status", "export function status() {\n  return 2;\n}\n"),
])
def test_a_name_for_a_default_export_stays_when_others_get_that_name(repo, file, code, mention, newer, capsys):
    (repo / "src" / file).parent.mkdir(exist_ok=True)
    (repo / "src" / file).write_text(code)
    _note(repo, f"The page starts with `{mention}`.")
    _commit(repo)
    was = _targets(repo)
    for f in ("one.ts", "two.ts"):
        (repo / "src" / f).write_text(newer)
    _past_the_gate(repo)
    capsys.readouterr()
    assert was and cli.main(["rebind"]) == 0 and _targets(repo) == was
    assert "rebound 0 notes" in capsys.readouterr().out


def test_a_name_stays_with_code_that_moved_when_others_define_it(repo):
    (repo / "src/pkg/tool.py").write_text(STORE)
    _note(repo, "`flush()` writes them all.")
    _commit(repo)
    _git(repo, "mv", "src/pkg/tool.py", "src/pkg/store.py")
    _past_the_gate(repo, log=FLUSH, net=FLUSH)
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/store.py#Store"}


def test_a_name_that_is_gone_is_called_gone_next_to_a_path_to_its_file(repo, capsys):
    """Found in review: it said that a file's name binds nothing, and `check` no longer said that `NavItem` doesn't exist."""
    code = "export function Header() {\n  return <b/>;\n}\n\nexport function NavItem() {\n  return <i/>;\n}\n"
    (repo / "src/Header.tsx").write_text(code)
    _note(repo, "`src/Header.tsx` has `Header`, which draws `NavItem`.")
    _commit(repo)
    (repo / "src/Header.tsx").write_text(code.replace("NavItem", "Entry"))
    _git(repo, "add", "-A")
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    assert "nothing checks `NavItem` (line 3) any more, because the code it named is gone" in capsys.readouterr().out
    assert st.load(repo / V).latest("N.md").dangling == ["NavItem"]


@pytest.mark.parametrize("file, path", [("Header.tsx", "src/Header.tsx"), ("api.py", "src/api.py#*")])
def test_a_path_to_a_file_that_was_renamed_is_called_gone(repo, file, path, capsys):
    """Found in review: it was called a module of over 600 lines."""
    (repo / "src" / file).write_text("export const Header = 1;\n" if file.endswith("x") else "Header = 1\n")
    _note(repo, f"The top of the page is `{path}`.")
    _commit(repo)
    _git(repo, "mv", f"src/{file}", f"src/other{file[-4:]}")
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "still right"]) == 0
    assert f"nothing checks `{path}` (line 3) any more, because the code it named is gone" in capsys.readouterr().out
    assert st.load(repo / V).latest("N.md").dangling == [path]


@pytest.mark.parametrize("file, code", [("web.ts", "const inner = { a: 1 };\nexport { inner as kind };\n"), ("kind.ts", "const inner = { a: 1 };\nexport default inner;\n")])
def test_rebind_leaves_a_word_that_newer_code_has_as_an_alias(repo, file, code, capsys):
    _note(repo, "An event has a `kind`.")
    _commit(repo)
    (repo / "src" / file).write_text(code)
    _past_the_gate(repo)
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo) == set()
    assert "1 word in 1 note is also the name of code written after the note" in capsys.readouterr().out
    assert cli.main(["coverage"]) == 0 and f"`kind` → `src/{file}#inner`" in capsys.readouterr().out


def test_the_order_of_names_is_no_news(repo, capsys):
    (repo / "src/pkg/tool.py").write_text(STORE + "\n    def reset(self):\n        return 0\n")
    _note(repo, "Rows are kept; `flush` writes them all, and `reset` drops them.")
    _commit(repo)
    s, t = st.load(repo / V).latest("N.md"), "src/pkg/tool.py#Store"
    assert s.bindings[t].qualnames == ["Store.flush", "Store.reset"]
    s.bindings[t].qualnames.reverse()
    st.put(repo / V, st.Stamp(**{**s.__dict__, "stamped": st.now_iso()}))
    assert cli.main(["rebind"]) == 0 and "rebound 0 notes" in capsys.readouterr().out


def test_a_name_stays_with_a_member_when_the_file_gets_an_alias(repo, capsys):
    props = "export interface Props {\n  load_config: string;\n}\n"
    (repo / "src/c.ts").write_text(props)
    _note(repo, "It starts with `load_config`.")
    _commit(repo)
    (repo / "src/c.ts").write_text(props + "const inner = { a: 1 };\nexport { inner as load_config };\n")
    _past_the_gate(repo)
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/c.ts#Props"}


def test_a_word_that_a_note_waits_for_is_ambiguous_like_any_other(repo, capsys):
    """Found in review: `rebind` bound it in every file."""
    _note(repo, "It polls until `deadline` passes.")
    _commit(repo)
    field = "class {}:\n    deadline: int = 0\n"
    _past_the_gate(repo, job=field.format("Job"), run=field.format("Run"))
    assert cli.main(["rebind"]) == 0 and _targets(repo) == set()
    assert "1 names in 1 notes are defined in several files" in capsys.readouterr().out


def test_coverage_lists_each_name_that_rebind_calls_ambiguous(repo, capsys):
    """Found in review: a word that `rebind` had just let go wasn't among them."""
    (repo / "src/pkg/a1.py").write_text(FLUSH)
    (repo / "src/pkg/a2.py").write_text(FLUSH)
    _note(repo, "Rows are written by `flush`.")
    _commit(repo)
    _bind(repo, "flush", a1="flush", a2="flush")
    _git(repo, "commit", "-qam", "bound by an old version")
    _past_the_gate(repo, a3="flush = 1\n")
    assert cli.main(["rebind"]) == 0 and "1 names in 1 notes are defined in several files" in capsys.readouterr().out
    assert cli.main(["coverage"]) == 0
    assert "1 name(s) defined in several files" in capsys.readouterr().out


def test_a_word_for_a_whole_file_stays_with_it(repo):
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "path_anchors": "file"}')
    (repo / "src/pkg/server.py").write_text("x = 1\n")
    _note(repo, "Requests go to the `server`.")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/server.py"}
    _past_the_gate(repo, app="class App:\n    def server(self):\n        return 1\n")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/server.py"}


def test_the_settings_of_git_do_not_hide_older_code(repo):
    """Found in review: with colours, no file seemed to be there when the note was written."""
    _git(repo, "config", "color.ui", "always")
    assert "HEAD:src/pkg/a.py" in gitx.grep(repo, "-w", "-F", "-e", "foo", "HEAD")


def test_a_newer_function_in_the_same_file_does_not_take_a_word_either(repo):
    (repo / "src/pkg/tool.py").write_text(STORE)
    _note(repo, "The `Store` keeps rows; `flush` writes them all.")
    _commit(repo)
    (repo / "src/pkg/tool.py").write_text(STORE + "\n\ndef flush():\n    return 0\n")
    _git(repo, "commit", "-qam", "past the gate")
    assert cli.main(["rebind"]) == 0
    _git(repo, "commit", "-qam", "rebound", "--allow-empty")
    _sub(repo, "src/pkg/tool.py", "return 1", "return 2")
    _git(repo, "commit", "-qam", "past the gate")
    assert _verify() == 1


def test_rebind_keeps_a_tie_that_a_later_edit_of_the_note_kept(repo):
    """The other `flush` is older than the last edit, which says nothing: the note still means what it was bound to."""
    (repo / "src/pkg/tool.py").write_text(STORE)
    _note(repo, "The `Store` keeps rows; `flush` writes them all.")
    _commit(repo)
    (repo / "src/pkg/log.py").write_text("def flush():\n    return 0\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    _note(repo, "The `Store` keeps rows; `flush` writes them all. Nothing else does.")
    _commit(repo)
    was = _targets(repo)
    assert cli.main(["rebind"]) == 0 and _targets(repo) == was and not any("log.py" in t for t in was)


@pytest.mark.parametrize("others", [0, 1])
def test_rebind_keeps_a_word_whose_code_moved_away_from_a_method_of_that_name(repo, others, capsys):
    """Found in review: `load` moved out, `Config.load` stayed, and the tie went to the method, or to nothing."""
    method = "class {}:\n    def load(self):\n        return 0\n"
    (repo / "src/pkg/conf.py").write_text("def load(p):\n    return p\n\n\n" + method.format("Config"))
    if others:
        (repo / "src/pkg/cache.py").write_text(method.format("Cache"))
    _note(repo, "The file is read by `load`.")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/conf.py#load"}
    (repo / "src/pkg/conf.py").write_text(method.format("Config"))
    (repo / "src/pkg/loader.py").write_text("def load(p):\n    return p\n")
    _git(repo, "add", "-A")
    assert cli.main(["ack", "N.md", "-m", "moved"]) == 0
    _git(repo, "commit", "-qm", "moved")
    assert _targets(repo) == {"src/pkg/loader.py#load"}
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/loader.py#load"}
    assert "rebound 0 notes" in capsys.readouterr().out


@pytest.mark.parametrize("newer", ["def kata():\n    return 0\n", "class Dojo:\n    def kata(self):\n        return 0\n"])
def test_newer_code_does_not_make_an_unbound_word_mean_the_older(repo, newer):
    """`kata`, a command's name, was the name of a method somewhere, and nothing was bound to it."""
    (repo / "src/pkg/tool.py").write_text("class Menu:\n    def kata(self):\n        return 1\n")
    _note(repo, "Run it as `kata`.")
    _commit(repo)
    _unbind(repo, "kata", "src/pkg/tool.py#Menu")
    (repo / "src/pkg/dojo.py").write_text(newer)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == set()


def test_a_word_in_a_file_the_settings_leave_out_says_nothing(repo):
    """It is still there, so it isn't what the later code was before it moved."""
    (repo / "vendor").mkdir()
    (repo / "vendor/lib.py").write_text("def kind():\n    return 1\n")
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "code_roots": ["src"]}')
    _note(repo, "An event has a `kind`.")
    _commit(repo)
    (repo / "src/pkg/tool.py").write_text("kind = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == set()


def test_coverage_says_rebind_binds_what_rebind_binds(repo, capsys):
    _note(repo, "An event has a `kind`, a `size` and a `flush`.")
    (repo / "src/pkg/a1.py").write_text("def size():\n    return 1\n")
    (repo / "src/pkg/a2.py").write_text("def size():\n    return 1\n")
    _commit(repo)
    (repo / "src/pkg/a2.py").unlink()  # so one `size` is left, which the note may have meant
    (repo / "src/pkg/tool.py").write_text("kind = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    row = next(r for r in coverage.coverage(repo, V) if r.note == "N.md")
    assert row.waiting == ["size"] and list(row.later) == ["kind"]
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/a1.py#size"}
    assert next(r for r in coverage.coverage(repo, V) if r.note == "N.md").waiting == []


def test_rebind_follows_a_word_whose_code_moved_together_with_the_code_roots(repo):
    """Found in review: the old folder was left out by the new settings, so it looked as if no code had had the word."""
    (repo / "lib").mkdir()
    (repo / "lib/sums.py").write_text("def total():\n    return 1\n")
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "code_roots": ["lib"]}')
    _note(repo, "The `total` is right.")
    _commit(repo)
    assert _targets(repo) == {"lib/sums.py#total"}
    _git(repo, "mv", "lib", "src/shop")
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "code_roots": ["src"]}')
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/shop/sums.py#total"}


def test_rebind_keeps_a_word_from_an_edit_that_is_not_committed_yet(repo):
    """Found in review: the last commit of the note is not when these words were written."""
    _note(repo, "An event.")
    _commit(repo)
    (repo / "src/pkg/tool.py").write_text("def check():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    _note(repo, "An event goes through `check`.")
    assert cli.main(["stamp", "N.md"]) == 0 and _targets(repo) == {"src/pkg/tool.py#check"}
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/tool.py#check"}


def test_a_later_word_in_several_files_is_listed_too(repo, capsys):
    _note(repo, "An event has a `kind`.")
    _commit(repo)
    for f in ("k", "l"):
        (repo / f"src/pkg/{f}.py").write_text("def kind():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo) == set()
    assert "1 word in 1 note is also the name of code" in capsys.readouterr().out
    assert cli.main(["coverage"]) == 0
    assert "N.md: `kind` → `src/pkg/k.py#kind` or `src/pkg/l.py#kind`" in capsys.readouterr().out


def test_rebind_binds_a_word_whose_code_was_there(repo):
    """What a new rule can see and the old one couldn't: the reason to run `rebind` after an upgrade."""
    (repo / "src/pkg/tool.py").write_text("kind = 1\n")
    _note(repo, "An event has a `kind`.")
    _commit(repo)
    _unbind(repo, "kind", "src/pkg/tool.py")
    assert cli.main(["rebind"]) == 0
    assert _targets(repo) == {"src/pkg/tool.py"}


# --- why a name isn't checked any more

@pytest.mark.parametrize("change, says", [
    (lambda p: p.write_text("export const a = 1;\n" * 601), "any more: a path to a module of over 600 lines binds only its default export. Name the code"),
    (lambda p: p.unlink(), "because the code it named is gone"),
])
def test_a_dropped_path_gets_its_real_reason(repo, change, says, capsys):
    big = repo / "src/pkg/big.ts"
    big.write_text("export const a = 1;\n")
    _note(repo, "See `src/pkg/big.ts` and `foo()`.")
    _commit(repo)
    assert "src/pkg/big.ts" in _targets(repo)
    change(big)
    _note(repo, "Corrected: see `src/pkg/big.ts` and `foo()`.")
    capsys.readouterr()
    _commit(repo)
    out = capsys.readouterr().out
    assert "nothing checks `src/pkg/big.ts` (line 3) any more" in out and says in out
    assert ("the code it named is gone" in out) == (not big.exists())


def test_a_path_the_settings_leave_out_is_not_called_gone(repo, capsys):
    (repo / "web").mkdir()
    (repo / "web/smoke.mjs").write_text("export default 1;\n")
    _note(repo, "See `web/smoke.mjs`.")
    _commit(repo)
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "code_roots": ["src"]}')
    _note(repo, "Corrected: see `web/smoke.mjs`.")
    capsys.readouterr()
    _commit(repo)
    out = capsys.readouterr().out
    assert "nothing checks `web/smoke.mjs` (line 3) any more: outside the `code_roots` in .asbuilt/config.json\n" in out
    assert "is gone" not in out and "Name the code" not in out  # which would not bind it


@pytest.mark.parametrize("mention, file", [("`tools.yml`", "tools.yml"), ("`src/pkg/a.py#foo`", "src/pkg/a.py")])
def test_a_file_the_settings_ignore_is_not_called_gone(repo, mention, file, capsys):
    (repo / "tools.yml").write_text("a: 1\n")
    _note(repo, f"See {mention}.")
    _commit(repo)
    assert _targets(repo)
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": "docs/vault", "ignore_paths": [file]}))
    _note(repo, f"Corrected: see {mention}.")
    capsys.readouterr()
    _commit(repo)
    out = capsys.readouterr().out
    assert "any more: left out by `ignore_paths` in .asbuilt/config.json" + (f" ({file})" if "#" in mention else "") + "\n" in out and "is gone" not in out


def test_a_name_that_is_gone_from_a_file_that_is_here_is_called_gone(repo, capsys):
    _note(repo, "See `src/pkg/a.py#foo`.")
    _commit(repo)
    (repo / "src/pkg/a.py").write_text("def other():\n    return 1\n")
    for n in ("A.md", "B.md"):
        _note(repo, "Nothing.", n)
    _note(repo, "Corrected: see `src/pkg/a.py#foo`.")
    capsys.readouterr()
    _commit(repo)
    assert "because the code it named is gone" in capsys.readouterr().out


# --- the versions of a workflow's actions

WORKFLOW = """on: push
jobs:
  test:
    steps:
      - uses: actions/checkout@v4
      - uses: "astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951" # v10.4.2
        with: {enable-cache: false}
      - run: pytest
"""
BUMPED = WORKFLOW.replace("@v4", "@v5").replace("36300bab3f61b84e19f32b6bd26b7897f3c7e951\" # v10.4.2", "a" * 40 + '" # v11.0.0')


@pytest.mark.parametrize("says, after, asks", [
    ("runs pytest", BUMPED, False),
    ("runs pytest", BUMPED.replace("pytest", "tox"), True),
    ("runs pytest", BUMPED.replace("setup-uv", "setup-ruff"), True),
    ("runs pytest", BUMPED + "      - run: ls\n", True),
    ("runs pytest", BUMPED.replace("@v5", "@main"), True),
    ("runs pytest", BUMPED.replace("@v5", "@" + "b" * 40), True),
    ("runs pytest", BUMPED.replace(" # v11.0.0", ""), True),
    ("checks out with v4", BUMPED, True),
    ("has V4 of checkout", BUMPED, True),
    ("uses `checkout@v4`", BUMPED, True),
    ("is on _v4_", BUMPED, True),
    ("pins setup-uv at _10.4.2_", BUMPED, True),
    ("has to stay below v5 of checkout", BUMPED, True),
    ("pins setup-uv at v10.4", BUMPED, True),
    ("pins setup-uv at 36300bab3f61", BUMPED, True),
    ("pins it at 10.4.2", BUMPED, True),
    ("is on v40 and 4.1 of something else", BUMPED, False),
    ("needs a contrast of 4.5", BUMPED, False),
    ("uses `checkout` at its latest", BUMPED, False),  # words alone don't ask: the project said that versions may change
])
def test_a_project_can_let_other_versions_of_actions_through(repo, says, after, asks, capsys):
    """Every Dependabot pull request asked about each note that names the workflow, and held up the deploy."""
    ci = repo / ".github/workflows/ci.yml"
    ci.parent.mkdir(parents=True)
    ci.write_text(WORKFLOW)
    _note(repo, f"`.github/workflows/ci.yml` {says}.")
    _versions_pass(repo)
    _commit(repo)
    ci.write_text(after)
    _git(repo, "commit", "-qam", "a bot, past the gate")
    capsys.readouterr()
    assert _verify() == int(asks)
    if asks:
        assert cli.main(["check", "N.md"]) == 1 and "ci.yml#" not in capsys.readouterr().out
    else:
        out = capsys.readouterr().out
        assert "1 of the changed need nobody" in out and "`action_versions` in config.json lets through: N.md" in out and "actions/checkout v4 → v5" in out
        assert cli.main(["ack"]) == 0
        assert _state(repo, "N.md").state == ck.FRESH


def test_other_versions_of_actions_ask_unless_the_project_says_otherwise(repo, capsys):
    """A note can speak of versions in more ways than a rule can read ("two majors behind", "Node 20")."""
    ci = repo / ".github/workflows/ci.yml"
    ci.parent.mkdir(parents=True)
    ci.write_text(WORKFLOW)
    _note(repo, "See `.github/workflows/ci.yml`.")
    _commit(repo)
    ci.write_text(BUMPED)
    _git(repo, "commit", "-qam", "a bot, past the gate")
    capsys.readouterr()
    assert _verify() == 1 and cli.main(["check", "N.md"]) == 1
    assert "only the versions of actions: actions/checkout v4 → v5" in capsys.readouterr().out  # so that it takes a minute
    _versions_pass(repo)
    assert _verify() == 0
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "action_versions": true}')
    capsys.readouterr()
    assert _verify() == 2
    assert '"action_versions" in config.json is "ask" or "pass", not True' in "".join(capsys.readouterr())


PINNED = WORKFLOW.replace("actions/checkout@v4", "actions/checkout@" + "c" * 40)


@pytest.mark.unit
@pytest.mark.parametrize("asks, text", [(True, "Uses `actions/checkout@v4`."), (True, "Checks out with v2."), (False, "Runs pytest on 3 runners.")])
def test_a_commit_without_its_version_could_be_any(asks, text):
    assert workflows.writes_one(text, ".github/workflows/ci.yml", PINNED, PINNED.replace("c" * 40, "d" * 40)) == asks


@pytest.mark.unit
def test_a_tag_that_moved_says_the_commits():
    a, b = (WORKFLOW.replace("36300bab3f61b84e19f32b6bd26b7897f3c7e951", x * 40) for x in "ab")
    assert workflows.only_versions(".github/workflows/ci.yml", a, b) == "astral-sh/setup-uv v10.4.2 (aaaaaaa) → v10.4.2 (bbbbbbb)"


@pytest.mark.parametrize("was, now, mention", [
    ("jobs:\n  a:\n    uses: org/repo/.github/workflows/x.yml@v1\n", "@v2", "ci.yml"),  # another repository's workflow, not an action
    ("steps:\n  - run: |\n      cat > x.yml <<E\n      - uses: actions/checkout@v1\n", "@v2", "ci.yml"),  # what a script writes
    ("steps:\n  - uses: actions/checkout@v1\n", "@v2", "ci.yml#*"),  # every change was asked for
])
def test_what_looks_like_an_actions_version_and_is_not_one_asks(repo, was, now, mention):
    ci = repo / ".github/workflows/ci.yml"
    ci.parent.mkdir(parents=True)
    ci.write_text(was)
    _note(repo, f"See `.github/workflows/{mention}`.")
    _versions_pass(repo)
    _commit(repo)
    ci.write_text(was.replace("@v1", now))
    _git(repo, "commit", "-qam", "past the gate")
    assert _verify() == 1


def test_the_gate_goes_by_the_settings_that_are_committed(repo, capsys):
    ci = repo / ".github/workflows/ci.yml"
    ci.parent.mkdir(parents=True)
    ci.write_text(WORKFLOW)
    _note(repo, "See `.github/workflows/ci.yml`.")
    _commit(repo)
    ci.write_text(BUMPED)
    _git(repo, "add", "-A")
    _versions_pass(repo)  # not staged
    assert pre_commit.main() == 1
    _git(repo, "add", "-A")
    assert pre_commit.main() == 0


# --- what `verify` and `compact` say about the notes they can say nothing about

def test_verify_says_why_a_note_is_unknown(repo, capsys):
    _note(repo, "No code here.")
    _note(repo, "Uses `foo()`.", "Gone.md")
    _commit(repo)
    (repo / V / "Gone.md").unlink()
    _git(repo, "commit", "-qam", "past the gate")
    capsys.readouterr()
    assert _verify() == 0
    out = capsys.readouterr().out
    assert "unknown (1), bound to no code, so nothing checks it: N.md" in out
    assert "unknown (1), the note is gone and its stamp is still here, which `asbuilt compact` drops: Gone.md" in out
    assert cli.main(["compact"]) == 0
    assert "no stamp is left for 1 note that is gone: Gone.md" in capsys.readouterr().out
    assert _verify() == 0 and "is gone" not in capsys.readouterr().out


def test_verify_lists_a_note_once(repo, capsys):
    """A note that waited for its code is not also one that is bound to no code."""
    _note(repo, "Calls `soon_here()`.")
    _commit(repo)
    (repo / "src/pkg/tool.py").write_text("def soon_here():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    capsys.readouterr()
    assert _verify() == 0
    out = capsys.readouterr().out
    assert "is here now, as after a merge" in out and "bound to no code" not in out and out.count("N.md") == 1


# --- a tie stays with the code it is to (found in the ninth review)

HANDLER = "export default function handler() { return 1; }\n"


@pytest.mark.parametrize("file, was, word, now, target", [
    # a function with the file's name appears beside the default export that went by it
    ("src/checkout.ts", HANDLER, "checkout()", HANDLER + "export function checkout() { return 2; }\n", "src/checkout.ts#checkout"),
    ("src/Header.tsx", "export default function Inner() { return 1; }\n", "Header", "export default function Main() { return 1; }\n", "src/Header.tsx"),
    ("src/Header.tsx", "export default function () { return 1; }\n", "Header", "export default function Header() { return 1; }\n", "src/Header.tsx"),
])
@pytest.mark.parametrize("how", ["rebind", "ack", "edit"])
def test_a_name_that_only_the_file_has_left_goes_to_what_has_it_now(repo, file, was, word, now, target, how, capsys):
    """The tie went to the file itself, which a bare name doesn't bind, so nothing checked it, "because the code is gone"."""
    (repo / file).write_text(was)
    _note(repo, f"It ends in `{word}`; `foo()`.")
    _commit(repo)
    assert any(t.startswith(file) for t in _targets(repo))
    (repo / file).write_text(now)
    if how == "rebind":
        _git(repo, "add", "-A")
        if pre_commit.main():
            assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
        _git(repo, "commit", "-qm", "x", "--no-verify")
        capsys.readouterr()
        assert cli.main(["rebind"]) == 0
    elif how == "ack":
        assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    else:
        _note(repo, f"It ends in `{word}`; `foo()`. Still.")
        _commit(repo)
    out = capsys.readouterr().out
    assert target in _targets(repo) and "any more" not in out
    before = _targets(repo)
    assert cli.main(["rebind"]) == 0 and "rebound 0 notes" in capsys.readouterr().out and _targets(repo) == before


def test_a_bare_file_name_that_stops_binding_means_the_code_of_that_name(repo, capsys):
    (repo / "src/pkg/gate.py").write_text("x = 1\n")
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault", "file_anchors": true}')
    _note(repo, "The `gate` decides.")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/gate.py"}
    (repo / "src/pkg/gate.py").write_text("x = 1\n\n\ndef gate():\n    return 1\n")
    (repo / ".asbuilt/config.json").write_text('{"vault": "docs/vault"}')
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "x")
    assert cli.main(["rebind"]) == 0 and _targets(repo) == {"src/pkg/gate.py#gate"}


SESSION = "class Session:\n    expires: int = 15\n    user: str = ''\n\n    def touch(self):\n        return 1\n"


@pytest.mark.parametrize("newer", [False, True])
def test_rebind_keeps_short_names_when_the_note_is_renamed(repo, newer, capsys):
    """They bound because the note is about their module, and only its name said so."""
    (repo / "src/shop").mkdir()
    (repo / "src/shop/session.py").write_text(SESSION)
    (repo / V / "session.md").write_text("A session has `expires` and `user`; `touch()` renews it.\n")
    _commit(repo)
    assert _targets(repo, "session.md") == {"src/shop/session.py#Session"}
    _git(repo, "mv", f"{V}/session.md", f"{V}/Login sessions.md")
    _commit(repo)
    if newer:
        (repo / "src/pkg/log.py").write_text("def user():\n    return 0\n")
        _commit(repo)
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and "rebound 0 notes" in capsys.readouterr().out
    assert _targets(repo, "Login sessions.md") == {"src/shop/session.py#Session"}
    _git(repo, "commit", "-qam", "rebound", "--allow-empty")
    _sub(repo, "src/shop/session.py", "= 15", "= 60")
    _commit(repo, blocked=True)


def test_a_key_does_not_give_way_to_a_newer_constant_of_its_name(repo, capsys):
    (repo / "src/theme.ts").write_text("export const settings = { colour: 1 };\n")
    (repo / V / "theme.md").write_text("The `colour` is set once.\n")
    _commit(repo)
    assert st.load(repo / V).latest("theme.md").meant()["colour"] == {"src/theme.ts": {"settings.colour"}}
    _git(repo, "mv", f"{V}/theme.md", f"{V}/Looks.md")
    (repo / "src/theme.ts").write_text("export const settings = { colour: 1 };\nexport const colour = 2;\n")
    _commit(repo)
    assert cli.main(["rebind"]) == 0
    assert st.load(repo / V).latest("Looks.md").meant()["colour"] == {"src/theme.ts": {"settings.colour"}}


def test_a_short_name_follows_its_file(repo, capsys):
    (repo / "src/store.py").write_text("class Store:\n    kind: int = 1\n")
    (repo / V / "N.md").write_text("# store.py\n\nIt has a `kind`.\n")
    _commit(repo)
    _git(repo, "mv", "src/store.py", "src/storage.py")
    capsys.readouterr()
    _commit(repo)
    assert _targets(repo) == {"src/storage.py#Store"} and "any more" not in capsys.readouterr().out


@pytest.mark.parametrize("folder", ["examples", "docs", "scripts", "tests"])
def test_a_key_that_is_gone_from_a_file_that_is_not_read_as_code_is_called_gone(repo, folder, capsys):
    (repo / folder / "basic").mkdir(parents=True)
    (repo / folder / "basic/package.json").write_text('{"scripts": {"build": "vite", "dev": "vite"}}\n')
    _note(repo, f"Run `{folder}/basic/package.json#scripts.build`, then `foo()`.")
    _commit(repo)
    assert f"{folder}/basic/package.json" in _targets(repo)
    (repo / folder / "basic/package.json").write_text('{"scripts": {"dev": "vite"}}\n')
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    assert "because the code it named is gone" in capsys.readouterr().out
    assert cli.main(["check", "N.md"]) == 0 and "which does not exist" in capsys.readouterr().out


@pytest.mark.parametrize("symbol", ["", "#card"])
def test_a_path_whose_alias_was_renamed_says_so(repo, symbol, capsys):
    alias = '{"compilerOptions": {"paths": {"%s/*": ["./src/*"]}}}'
    (repo / "tsconfig.json").write_text(alias % "@")
    (repo / "src/ui").mkdir()
    (repo / "src/ui/card.ts").write_text("export const card = 1;\n")
    _note(repo, f"See `@/ui/card.ts{symbol}` and `foo()`.")
    _commit(repo)
    assert any(t.startswith("src/ui/card.ts") for t in _targets(repo))
    (repo / "tsconfig.json").write_text(alias % "~")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0
    out = capsys.readouterr().out
    assert "the path doesn't lead there any more. Write it from the root of the repository" in out and "lines" not in out and "gone" not in out


def test_renaming_a_note_does_not_date_its_words(repo, capsys):
    _note(repo, "An event has a `kind`.")
    _commit(repo)
    (repo / "src/pkg/log.py").write_text("def kind():\n    return 1\n")
    _commit(repo)
    for name in ("Events.md", "Naïve events.md"):
        _git(repo, "mv", f"{V}/N.md" if name == "Events.md" else f"{V}/Events.md", f"{V}/{name}")
        _commit(repo)
    capsys.readouterr()
    assert cli.main(["rebind"]) == 0 and _targets(repo, "Naïve events.md") == set()
    assert "1 word in 1 note is also the name of code written after the note" in capsys.readouterr().out


def test_a_word_that_goes_where_other_code_of_the_note_moved_is_announced(repo, capsys):
    """`total` left for a file that `flush` moved to, unchanged. That is a reason to name it, not to keep quiet."""
    (repo / "src/a.py").write_text("def flush():\n    return 1\n")
    (repo / "src/b.py").write_text("def total():\n    return 1\n")
    _note(repo, "First `flush()`, then `total()`.")
    _commit(repo)
    (repo / "src/a.py").unlink()
    (repo / "src/b.py").unlink()
    (repo / "src/c.py").write_text("def flush():\n    return 1\n\n\ndef total():\n    return 2\n")
    _git(repo, "add", "-A")
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    out = capsys.readouterr().out
    assert _targets(repo) == {"src/c.py#flush", "src/c.py#total"}
    assert "`total()` (line 3) means the one in src/c.py from here on; it was bound to src/b.py" in out and "`flush()` (line" not in out


# --- what the fixes for the ninth review got wrong (found in the tenth)

@pytest.mark.parametrize("setting", [{"path_anchors": "file"}, {"file_anchors": True}])
@pytest.mark.parametrize("files", [
    {"src/p.ts": "export function server() { return 1; }\n"},
    {"src/p.ts": "export function server() { return 1; }\n", "src/q.ts": "export function server() { return 2; }\n"},
    {"src/server.ts": "export const port = 1;\nexport class App { server = 1; }\nexport function start() { function server() {} }\n"},
], ids=["one file", "two files", "the same file"])
def test_a_file_stays_bound_after_the_setting_is_off_until_the_note_is_edited(repo, setting, files, capsys):
    """An ack that nobody made, for a comment, moved the tie to a function of that name."""
    (repo / "src/server.ts").write_text("export const port = 1;\n")
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, **setting}))
    _note(repo, "The `server` listens.")
    _commit(repo)
    assert _targets(repo) == {"src/server.ts"}
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V}))
    _commit(repo)
    for path, text in files.items():
        (repo / path).write_text(text)
    _git(repo, "add", "-A")
    if pre_commit.main():
        assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    _git(repo, "commit", "-qm", "x")
    (repo / "src/server.ts").write_text("// The port.\n" + (repo / "src/server.ts").read_text())
    _commit(repo)
    capsys.readouterr()
    assert _targets(repo) == {"src/server.ts"} and st.load(repo / V).latest("N.md").bindings["src/server.ts"].qualnames == [""]
    _sub(repo, "src/server.ts", "port = 1", "port = 2")
    _commit(repo, blocked=True)


def test_an_edit_that_unbinds_a_file_says_why(repo, capsys):
    (repo / "src/server.ts").write_text("export const port = 1;\n")
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "path_anchors": "file"}))
    _note(repo, "The `server` listens; `foo()`.")
    _commit(repo)
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V}))
    _note(repo, "The `server` listens; `foo()`. Still.")
    capsys.readouterr()
    _commit(repo)
    out = capsys.readouterr().out
    assert "`server` (line 3) any more: by itself it is only the name of a file (src/server.ts)" in out and "gone" not in out


@pytest.mark.parametrize("path, code, word, gone, left", [
    ("src/cache.ts", "export class Cache { load() { return 1; } other() {} }\nexport const opts = { load: 5 };\n", "load()", "load() { return 1; } ", "opts"),
    ("src/sum.ts", "export function total() { return 1; }\nexport function report() { function total() { return 2; } return total(); }\n", "total()",
     "export function total() { return 1; }\n", "report"),
    ("src/pkg/job.py", "def status():\n    return 1\n\n\nclass Job:\n    status: int = 0\n", "status", "def status():\n    return 1\n", "Job"),
    ("src/pipe.ts", "export function flush() { return 1; }\nexport const handlers = { flush: 1 };\n", "flush()", "export function flush() { return 1; }\n", "handlers"),
], ids=["a key", "a closure", "a field", "a key of a constant"])
@pytest.mark.parametrize("how", ["ack", "edit"])
@pytest.mark.parametrize("elsewhere", [False, True])
def test_what_is_gone_does_not_pass_its_tie_to_a_short_name_in_the_file(repo, path, code, word, gone, left, how, elsewhere, capsys):
    """`opts.load` is no `load()`, and only the note's own module makes a word mean such a thing."""
    (repo / path).write_text(code)
    _note(repo, f"It ends in `{word}`; `foo()`.")
    _commit(repo)
    assert any(t.startswith(path) for t in _targets(repo))
    (repo / path).write_text(code.replace(gone, ""))
    if elsewhere:
        (repo / "src/pkg/new.py").write_text(f"def {word.removesuffix('()')}():\n    return 3\n")
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1
    capsys.readouterr()
    if how == "edit":
        _note(repo, f"It ends in `{word}`; `foo()`. Still.")
        _commit(repo)
    else:
        assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
        _git(repo, "commit", "-qm", "x")
    out = capsys.readouterr().out
    if elsewhere:
        assert f"`{word}` (line 3) means the one in src/pkg/new.py from here on; it was bound to {path}" in out
        _sub(repo, "src/pkg/new.py", "return 3", "return 4")
        _commit(repo, blocked=True)
    else:
        assert f"nothing checks `{word}` (line 3) any more" in out and _targets(repo) == {"src/pkg/a.py#foo"}


@pytest.mark.parametrize("path", ["src/checkout.ts", "src/checkout.tsx"])
@pytest.mark.parametrize("how", ["ack", "rebind", "edit"])
def test_a_tie_that_moves_within_its_file_is_announced(repo, path, how, capsys):
    """`handler` is still there, and nothing asks about it from then on."""
    (repo / path).write_text(HANDLER)
    _note(repo, "It ends in `checkout()`; `foo()`.")
    _commit(repo)
    (repo / path).write_text(HANDLER + "export function checkout() { return 2; }\n")
    if how != "rebind":  # which leaves a note alone while one of its names waits for an answer
        _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "x")
    if how == "edit":
        _note(repo, "It ends in `checkout()`; `foo()`. Still.")
        _git(repo, "add", "-A")
        pre_commit.main()
    else:
        assert cli.main(["ack", "N.md", "-m", "fine"] if how == "ack" else ["rebind"]) == 0
    out = capsys.readouterr().out
    if how == "rebind":
        assert f"These names are bound to other code than before:\n  N.md: `checkout()` (line 3): `checkout` in {path}, was `handler`" in out
    else:
        assert f"`checkout()` (line 3) means `checkout` in {path} from here on; it was bound to `handler`." in out
    assert "foo()` (line" not in out


@pytest.mark.parametrize("path, code, text, gone", [
    ("src/Panel.tsx", "export interface Props { reset: number }\nexport function reset() { return 1; }\nexport function Panel() { return 1; }\n",
     "`<Panel />` calls `reset`, unless `Props.reset`.", "export function reset() { return 1; }\n"),
    ("src/Sum.tsx", "export function reset() { return 1; }\nexport function report() { function reset() { return 2; } return reset(); }\n",
     "`reset()` is not `report.reset`.", "export function reset() { return 1; }\n"),
    ("src/cache.mjs", "export class Cache { reset() { return 1; } other() {} }\nexport const opts = { reset: 5 };\n",
     "`reset()` follows `opts.reset`.", "reset() { return 1; } "),
])
@pytest.mark.parametrize("how", ["ack", "edit"])
def test_nor_to_a_namesake_that_the_note_names_too(repo, path, code, text, gone, how, capsys):
    """In these languages a stamp holds what the note names in a file together, not for each mention."""
    (repo / path).write_text(code)
    _note(repo, text)
    _commit(repo)
    (repo / path).write_text(code.replace(gone, ""))
    (repo / "src/hooks.ts").write_text("export function reset() { return 2; }\n")
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1
    if how == "edit":
        _note(repo, text + " Still.")
        _commit(repo)
    else:
        assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
        _git(repo, "commit", "-qm", "x")
    assert f"means the one in src/hooks.ts from here on; it was bound to {path}" in capsys.readouterr().out
    _sub(repo, "src/hooks.ts", "return 2", "return 3")
    _commit(repo, blocked=True)


@pytest.mark.parametrize("path, code, new, text, says", [
    # the class only has another name, and the note was asked about that
    ("src/pkg/s.py", "class Session:\n    field_a: int = 1\n    field_b: int = 2\n", ("Session", "LoginSession"), "`field_a`, `field_b`", []),
    ("src/s.tsx", "export class Session { fieldAaaa = 1; load() {} }\n", ("Session", "LoginSession"), "`fieldAaaa`, `load()`", []),
    # a method is a function now. The stamp has both methods, and nothing says which of them was meant here
    ("src/pkg/s.py", "class C:\n    def load(self):\n        return 1\n\n    def loader_run(self):\n        return 2\n",
     ("class C:\n    def load(self):\n        return 1\n", "def load():\n    return 1\n\n\nclass C:\n"), "`load()`, `loader_run()`",
     ["`load()` (line 3) means `load` in src/pkg/s.py from here on; it was bound to another name there."]),
    # alone in its file, it is named
    ("src/pkg/s.py", "class C:\n    def load(self):\n        return 1\n\n    x = 2\n",
     ("class C:\n    def load(self):\n        return 1\n", "def load():\n    return 1\n\n\nclass C:\n"), "`load()`",
     ["`load()` (line 3) means `load` in src/pkg/s.py from here on; it was bound to `C.load`."]),
    ("src/Header.tsx", "export default function Inner() { return 1; }\n", ("Inner", "Header"), "`Header`",
     ["`Header` (line 3) means `Header` in src/Header.tsx from here on; it was bound to `Inner`."]),
    # beside a key that is gone, its own name, a namesake, another spelling, its full name
    ("src/Header.tsx", "export default function Inner() { return 1; }\nexport const settings = { status: 1, size: 2 };\n",
     ("function Inner() { return 1; }\nexport const settings = { status: 1,", "function Header() { return 1; }\nexport const settings = {"),
     "`Header`, `settings.status`",
     ["`Header` (line 3) means `Header` in src/Header.tsx from here on; it was bound to another name there."]),
    ("src/Header.tsx", "export default function Inner() { return 1; }\nexport const settings = { status: 1, size: 2 };\n",
     ("Inner", "Main"), "`Header` is `Inner`; `settings.size`",
     ["`Header` (line 3) means `Main` in src/Header.tsx from here on; it was bound to another name there."]),
    ("src/c.mjs", "export class Cache { load() { return 1; } }\nexport const opts = { load: 1 };\n",
     ("export class Cache { load() { return 1; } }", "export function load() { return 1; }"), "`load()` reads `opts.load`",
     ["`load()` (line 3) means `load` in src/c.mjs from here on; it was bound to another name there."]),
    ("src/c.mjs", "export default function main() { return 0; }\nexport class Cache { load() { return 1; } }\n",
     ("export class Cache { load() { return 1; } }", "export function load() { return 1; }"), "`load()` in `src/c.mjs`; `load` is quick",
     [f"`{w}` (line 3) means `load` in src/c.mjs from here on; it was bound to another name there, or to the whole file." for w in ("load", "load()")]),
    ("src/c.mjs", "export default function main() { return 0; }\nexport class Cache { load() { return 1; } }\n",
     ("export class Cache { load() { return 1; } }", "export function load() { return 1; }"), "`load()` in `src/c.mjs` is `Cache.load`",
     ["`load()` (line 3) means `load` in src/c.mjs from here on; it was bound to another name there, or to the whole file."]),
    # the file's own name meant its default export, and only looks like the field of a class with another name
    ("src/resetForm.tsx", "export interface Props { resetForm: number }\nexport default function doIt() { return 1; }\n",
     ("export interface Props { resetForm: number }\nexport default", "export interface FormProps { resetForm: number }\nexport"),
     "`resetForm` takes `Props.resetForm`",
     ["`resetForm` (line 3) means `FormProps.resetForm` in src/resetForm.tsx from here on; it was bound to another name there."]),
], ids=["a class", "a class in tsx", "a method", "a method alone", "a default export alone", "a default export", "a default export that the note names",
        "a namesake", "two spellings", "its full name too", "the name of the file"])
def test_what_is_said_of_a_name_that_means_other_code_in_its_file(repo, path, code, new, text, says, capsys):
    (repo / path).write_text(code)
    _note(repo, text + ".")
    _commit(repo)
    before = _targets(repo)
    _sub(repo, path, *new)
    capsys.readouterr()
    assert before and cli.main(["ack", "N.md", "-m", "fine"]) == 0
    out = capsys.readouterr().out
    assert [l.removeprefix("N.md: ").split(" If that")[0] for l in out.splitlines() if "from here on" in l] == says


def test_a_default_export_that_is_gone_is_called_gone_also_beside_its_path(repo, capsys):
    (repo / "src/Header.tsx").write_text("export default function Inner() { return 1; }\n")
    _note(repo, "The `Header` is in `src/Header.tsx`.")
    _commit(repo)
    (repo / "src/Header.tsx").write_text("export const x = 1;\n")
    _note(repo, "The `Header` is in `src/Header.tsx`. Still.")
    capsys.readouterr()
    _commit(repo)
    assert "`Header` (line 3) any more, because the code it named is gone" in capsys.readouterr().out


def test_a_path_is_not_said_to_mean_other_code_when_its_file_exports_something_else(repo, capsys):
    (repo / "src/Header.ts").write_text("export default function Header() { return 1; }\n")
    _note(repo, "See `src/Header.ts`.")
    _commit(repo)
    (repo / "src/Header.ts").write_text("export default function Banner() { return 1; }\n")
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0 and "from here on" not in capsys.readouterr().out


def test_coverage_does_not_call_a_bound_name_dangling(repo, capsys):
    (repo / "src/theme.ts").write_text("export const settings = { page_title: 1 };\n")
    (repo / V / "theme.md").write_text("The `page_title` is set once.\n")
    _commit(repo)
    _git(repo, "mv", f"{V}/theme.md", f"{V}/Looks.md")
    _commit(repo)
    assert cli.main(["rebind"]) == 0 and _targets(repo, "Looks.md") == {"src/theme.ts#settings"}
    capsys.readouterr()
    assert cli.main(["coverage", "--json"]) == 0
    note = next(n for n in json.loads(capsys.readouterr().out) if n["note"] == "Looks.md")
    assert note["anchored"] == 1 and note["dangling"] == []
    (repo / "src/theme.ts").write_text("export const settings = { size: 1 };\n")
    assert cli.main(["coverage", "--json"]) == 0
    note = next(n for n in json.loads(capsys.readouterr().out) if n["note"] == "Looks.md")
    assert note["dangling"] == ["page_title"]


SERVER = "export const port = 1;\nexport function start() {\n  function server() { return 5; }\n  return server();\n}\n"
KIND = "export interface Props { kind: number }\nexport const other = 1;\n"


@pytest.mark.parametrize("cfg, path, code, text, change", [
    ({"path_anchors": "file"}, "src/server.mjs", SERVER, "The `server` module has `start.server`; `foo()`.", ("port = 1", "port = 2")),
    ({"file_anchors": True}, "src/kind.tsx", KIND, "The `kind` module has `Props.kind`; `foo()`.", ("other = 1", "other = 2")),
])
@pytest.mark.parametrize("how", ["comment", "ack", "edit", "rebind"])
def test_a_bound_file_stays_bound_when_the_note_also_names_its_namesake_in_it(repo, cfg, path, code, text, change, how):
    (repo / ".asbuilt").mkdir(exist_ok=True)
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, **cfg}))
    (repo / path).write_text(code)
    _note(repo, text)
    _commit(repo)
    whole = lambda: "" in next(b.qualnames for t, b in st.load(repo / V).latest("N.md").bindings.items() if t.startswith(path))
    assert whole()
    if how == "comment":
        (repo / path).write_text("// c\n" + code)
    elif how == "ack":
        _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
        assert all(cli.main(["ack", n, "-m", "fine"]) == 0 for n in ("A.md", "N.md"))
    elif how == "edit":
        _note(repo, text + " Still.")
    else:
        assert cli.main(["rebind"]) == 0
        _git(repo, "commit", "--allow-empty", "-qm", "x")
    if how != "rebind":
        _commit(repo)
    assert whole()
    _sub(repo, path, *change)
    _commit(repo, blocked=True)


def test_an_ack_keeps_the_file_whose_default_export_moved_away(repo, capsys):
    """Another file of that name isn't what the word meant."""
    (repo / ".asbuilt").mkdir(exist_ok=True)
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "path_anchors": "file"}))
    (repo / "src/kind.mjs").write_text("export default function Main() { return 1; }\nexport const other = 1;\n")
    _note(repo, "The `kind` is one; `foo()`.")
    _commit(repo)
    (repo / "src/kind.py").write_text("x = 1\n")
    _commit(repo)
    (repo / "src/kind.mjs").write_text("export const other = 1;\n")
    (repo / "src/x.ts").write_text("export function Main() { return 1; }\n")
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    assert "`kind` (line 3) means `src/kind.mjs` as a whole from here on; it was bound to `Main`." in capsys.readouterr().out
    _git(repo, "commit", "-qm", "x")
    _sub(repo, "src/kind.mjs", "other = 1", "other = 2")
    _commit(repo, blocked=True)


def test_a_renamed_default_export_does_not_pass_its_tie_to_a_field_that_the_note_names(repo, capsys):
    (repo / "src/reset.tsx").write_text("export interface Props { reset: number }\nexport default function doReset() { return 1; }\n")
    _note(repo, "The `reset` is not `Props.reset`; `doReset()`.")
    _commit(repo)
    _sub(repo, "src/reset.tsx", "doReset", "clear")
    _git(repo, "add", "-A")
    assert pre_commit.main() == 1
    capsys.readouterr()
    assert cli.main(["ack", "N.md", "-m", "fine"]) == 0
    out = capsys.readouterr().out
    assert "`reset` (line 3) means `clear` in src/reset.tsx from here on; it was bound to another name there." in out


def test_a_binding_made_by_mistake_is_not_missed(repo, capsys):
    """Until 0.5 a bare `config.json` could mean asbuilt's own settings. A note that is bound to those by mistake loses nothing with them."""
    _note(repo, "Uses `foo()`. The server reads `config.json`.")
    _commit(repo)
    s = st.load(repo / V).latest("N.md")
    key = astdiff.member_hash(json.dumps({"vault": V}), "vault", path="config.json")
    for own in (".asbuilt/config.json", ".livedocs/config.json"):
        s.bindings[own], s.mentions[own] = st.Binding("drift:1", "", ["vault"], {"vault": key}), [["config.json", 3]]
    (repo / "app.config.json").write_text(json.dumps({"vault": V}))  # no place for the settings of `.livedocs/` to have moved to
    _git(repo, "add", "-A")
    assert s.meant() == {"foo()": {"src/pkg/a.py": {"foo"}}} and s.paths() == {"src/pkg/a.py"}
    st.put(repo / V, s)
    ws = Workspace.at(repo, V)
    p = planner.plan(ws, "N.md", (repo / V / "N.md").read_text(), sy.index_worktree(repo), s, rules=True)
    assert p.lost == [] and p.dangling == [] and set(p.quals) == {"src/pkg/a.py#foo"}
    assert cli.main(["rebind"]) == 0
    out = capsys.readouterr().out
    assert "rebound 1 note;" in out and "Nothing checks" not in out and _targets(repo) == {"src/pkg/a.py#foo"}
    s.mentions[".asbuilt/config.json"] = [[".asbuilt/config.json", 3]]  # a note that does write about them
    assert ".asbuilt/config.json" in s.meant()
