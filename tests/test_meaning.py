"""What a mention means stays what it meant when the note was stamped: a file or a function that has the same
name by now must not take its place, and neither must a second definition, a move or a file that can't be read."""

import json
import shutil

import pytest

from asbuilt import astdiff, check as ck, cli, coverage, stamp as stp, stamps as st, symbols as sy, ts
from asbuilt.hooks import pre_commit
from test_records import V, _commit, _git, _sub, _verify, repo  # noqa: F401  (a fixture)
from test_what_binds import _note, _targets

pytestmark = pytest.mark.skipif(shutil.which("drift") is None, reason="drift is not installed")


def _write(r, path, text):
    (r / path).parent.mkdir(parents=True, exist_ok=True)
    (r / path).write_text(text)


def _stamp(r, note="N.md"):
    return st.load(r / V).latest(note)


def _names(r):
    return {t: b.qualnames for t, b in _stamp(r).bindings.items()}


def _hashed_as(r, target, q, h):
    """Rewrite one member hash, as an earlier version would have made it."""
    s = _stamp(r)
    s.bindings[target].members[q] = h
    st.put(r / V, s)


STORE = "class C:\n    def load(self):  # c1\n        return 1\n"


# --- the same name, somewhere else ---

@pytest.mark.parametrize("edit", [False, True])
@pytest.mark.parametrize("where", ["src/pkg/c.py", "src/pkg/d.py"])
def test_a_method_is_not_the_function_that_appears_later(repo, where, edit):
    _write(repo, "src/pkg/c.py", STORE)
    _note(repo, "It calls `load()`.")
    _commit(repo)
    _write(repo, where, (STORE if where.endswith("c.py") else "") + "\n\ndef load():\n    return 2\n")
    _commit(repo)
    _sub(repo, *((f"{V}/N.md", "It calls", "It always calls") if edit else ("src/pkg/c.py", "c1", "c2")))
    _commit(repo)
    assert _names(repo) == {"src/pkg/c.py#C": ["C.load"]}
    _sub(repo, "src/pkg/c.py", "return 1", "return 11")
    _commit(repo, blocked=True)


def test_rebind_still_goes_by_the_rules(repo):
    _write(repo, "src/pkg/c.py", STORE)
    _note(repo, "It calls `load()`.")
    _commit(repo)
    _write(repo, "src/pkg/d.py", "def load():\n    return 2\n")
    _commit(repo)
    stp.rebind(repo, V, reason="rebind: test")
    assert _targets(repo) == {"src/pkg/d.py#load"}


def test_a_class_that_moves_takes_its_mentions_along(repo, capsys):
    _write(repo, "src/pkg/c.py", STORE)
    _note(repo, "It calls `load()`.")
    _commit(repo)
    _write(repo, "src/pkg/z.py", "def load():\n    return 2\n")
    _commit(repo)
    _git(repo, "mv", "src/pkg/c.py", "src/pkg/moved.py")
    _commit(repo)
    assert "auto-acked" in capsys.readouterr().out and _names(repo) == {"src/pkg/moved.py#C": ["C.load"]}


@pytest.mark.parametrize("mention", ["src/util/fmt", "src/util/fmt#make"])
def test_a_path_without_an_extension_stays_on_its_file(repo, mention):
    _write(repo, "src/util/fmt.js", "// c1\nexport function make() { return 1 }\n")
    _note(repo, f"See `{mention}`.")
    _commit(repo)
    before = _targets(repo)
    _write(repo, "src/util/fmt.ts", "export function make() { return 2 }\n")
    _commit(repo)
    _sub(repo, "src/util/fmt.js", "c1", "c2")
    _commit(repo)
    assert _targets(repo) == before and all(t.startswith("src/util/fmt.js") for t in before)


def test_an_edit_leaves_a_path_where_it_was(repo):
    _write(repo, "svc/config.yaml", "a: 1\n")
    _note(repo, "Limits are in `config.yaml`.")
    _commit(repo)
    _write(repo, "config.yaml", "b: 1\n")
    _commit(repo)
    _sub(repo, f"{V}/N.md", "Limits", "All limits")
    _commit(repo)
    assert _targets(repo) == {"svc/config.yaml"}


def test_an_edit_does_not_pick_the_file_that_did_not_change(repo, capsys):
    """A stamp from before 0.4 bound a name in every file that has it."""
    for f in ("b", "c"):
        _write(repo, f"src/pkg/{f}.py", f"def run():\n    return '{f}'\n")
    _note(repo, "It uses `pkg/b.py#run`, `pkg/c.py#run`.")
    _commit(repo)
    s = _stamp(repo)
    s.mentions = {t: [["run()", 3]] for t in s.mentions}
    _note(repo, "It uses `run()`.")
    s.note_hash = st.note_hash((repo / V / "N.md").read_text())
    st.put(repo / V, s)
    _commit(repo)
    _sub(repo, f"{V}/N.md", "It uses", "It also uses")
    _sub(repo, "src/pkg/b.py", "'b'", "'bb'")
    _commit(repo)
    assert "defined in several files" in capsys.readouterr().out and _stamp(repo).ambiguous == ["run()"]


def test_one_of_two_copies_removed_is_no_move(repo, capsys):
    _write(repo, "src/pkg/c.py", "def retry():\n    return 3\n\n\ndef other():\n    return 1\n")
    _note(repo, "The worker retries with `retry()`.")
    _commit(repo)
    _write(repo, "src/pkg/d.py", "def retry():\n    return 3\n")
    _commit(repo)
    _sub(repo, "src/pkg/c.py", "def retry():\n    return 3\n\n\n", "")
    _commit(repo, blocked=True)
    assert "src/pkg/c.py#retry: no longer found" in capsys.readouterr().out
    _git(repo, "commit", "-qam", "past the gate")
    assert _verify() == 0  # by now the history says that both came from the same code


# --- every definition ---

@pytest.mark.parametrize("mention, code, later", [
    ("again()", "def again():\n    return 1\n", "\n\ndef again():\n    return 2\n"),
    ("again()", "def again():\n    return 1\n", "\n\nagain = print(again)\n"),
    ("P.size", "class P:\n    @property\n    def size(self):\n        return 1\n", "\n    @size.setter\n    def size(self, v):\n        pass\n"),
    ("LIMIT_X", "LIMIT_X = 3\n", "LIMIT_X = 4\n"),
    ("EXTS_X", "EXTS_X = ['a']\n", "EXTS_X += ['b']\n"),
])
def test_a_second_definition_is_a_change(repo, capsys, mention, code, later):
    _write(repo, "src/pkg/c.py", code)
    _note(repo, f"See `{mention}`.")
    _commit(repo)
    _write(repo, "src/pkg/c.py", code + later)
    _commit(repo, blocked=True)
    out = capsys.readouterr().out
    assert "defined twice in the file now, once before" in out and "was:" not in out


@pytest.mark.parametrize("mention, code, target, a, b", [
    ("P.size", "class P:\n    @property\n    def size(self):\n        return 1\n\n    @size.setter\n    def size(self, v):\n        self.v = v\n",
     "src/pkg/c.py#P", "= v", "= v * 2"),
    ("EXTS_X", "EXTS_X = ['a']\nEXTS_X += ['b']\n", "src/pkg/c.py", "'b'", "'c'"),
])
def test_a_stamp_that_hashed_only_the_first_definition(repo, mention, code, target, a, b):
    """0.2 to 0.4 did. Nothing to ask while the code is what it was, and then every definition counts."""
    _write(repo, "src/pkg/c.py", code)
    _note(repo, f"See `{mention}`.")
    _commit(repo)
    _hashed_as(repo, target, mention, "py2:" + astdiff._py_member_hash(code, mention))
    _commit(repo)
    assert ck.check(repo, V, "N.md").state == ck.FRESH
    _sub(repo, "src/pkg/c.py", a, b)
    _commit(repo, blocked=True)


def test_a_method_of_the_second_class_of_that_name(repo):
    _write(repo, "src/pkg/c.py", "class S:\n    def go(self):\n        pass\n\n\nclass S:\n    def stop(self):\n        return 1\n")
    _note(repo, "`S.stop` ends it.")
    _commit(repo)
    _sub(repo, "src/pkg/c.py", "return 1", "return 2")
    _commit(repo, blocked=True)


# --- files that can't be read, or start with a byte-order mark ---

BROKEN = "[project\nversion = "


def test_a_key_stamped_while_its_file_is_broken_is_asked_about(repo):
    _write(repo, "pyproject.toml", BROKEN + '"1"\n')
    _note(repo, "The version is `pyproject.toml#project.version`.")
    _commit(repo)
    _write(repo, "pyproject.toml", '[project]\nversion = "1"\n')
    _commit(repo, blocked=True)
    assert cli.main(["ack", "N.md", "-m", "it is 1"]) == 0
    _commit(repo)
    _write(repo, "pyproject.toml", '[project]\nversion = "1"\nname = "x"\n')
    _commit(repo)
    _write(repo, "pyproject.toml", '[project]\nversion = "2"\n')
    _commit(repo, blocked=True)


@pytest.mark.parametrize("mention, path, good, bad, changed", [
    ("pyproject.toml#project.version", "pyproject.toml", '[project]\nversion = "1"\n', BROKEN + '"1"\n', '[project]\nversion = "2"\n'),
    ("tool", "src/pkg/c.py", "def tool():\n    return 1\n", "def tool(:\n    return 1\n", "def tool():\n    return 2\n"),
    ("tool()", "src/pkg/c.ts", "export function tool() { return 1 }\n", "export function tool( { return 1\n", "export function tool() { return 2 }\n"),
])
def test_an_edit_while_the_file_is_broken_keeps_what_it_bound(repo, capsys, mention, path, good, bad, changed):
    _write(repo, path, good)
    _note(repo, f"See `{mention}`.")
    _commit(repo)
    _write(repo, path, bad)
    _sub(repo, f"{V}/N.md", "See", "Do see")
    _commit(repo)
    assert "gone" not in capsys.readouterr().out
    _write(repo, path, good)
    _commit(repo)
    assert _verify() == 0
    _write(repo, path, changed)
    _commit(repo, blocked=True)


def test_a_byte_order_mark_hides_nothing(repo):
    _write(repo, "src/pkg/c.py", "\ufeffdef marked():\n    return 1\n")
    _write(repo, "tsconfig.json", '\ufeff{"compilerOptions": {"paths": {"@ui/*": ["web/ui/*"]}}}\n')
    _write(repo, "web/ui/Card.tsx", "export default function Card() { return 1 }\n")
    _note(repo, "`marked()` and `@ui/Card`.")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/c.py#marked", "web/ui/Card.tsx"}
    _sub(repo, "src/pkg/c.py", "return 1", "return 2")
    _commit(repo, blocked=True)


def test_a_tsconfig_that_unsets_paths():
    assert ts.path_aliases({"tsconfig.json": '{"compilerOptions": {"paths": null, "baseUrl": null}}'}.get) == []


# --- until ---

@pytest.mark.parametrize("text", ["No export until `publish`.", "No export until\n`publish` is there.", "No export until **`publish`**."])
def test_until_a_plain_word(repo, capsys, text):
    _note(repo, text + " Uses `foo()`.")
    _commit(repo)
    _write(repo, "src/pkg/c.py", "def publish():\n    pass\n")
    _commit(repo, blocked=True)
    line = 4 if "\n" in text else 3
    assert f"src/pkg/c.py#publish: exists now, and the note says something isn't there until `publish` does. Note lines mentioning it: {line}." \
        in capsys.readouterr().out
    assert cli.main(["ack", "N.md", "-m", "publish isn't the export"]) == 0
    _commit(repo)
    _sub(repo, "src/pkg/a.py", "c1", "c2")
    _commit(repo)
    assert _verify() == 0


def test_until_a_word_that_was_there_already(repo):
    _write(repo, "src/pkg/server.py", "X = 1\n")
    _note(repo, "Clients wait until `server` answers `foo()`.")
    _commit(repo)
    for a, b in (("c1", "c2"), ("c2", "c3")):
        _sub(repo, "src/pkg/a.py", a, b)
        _commit(repo)
        assert _verify() == 0


def test_until_a_key_says_which(repo, capsys):
    _write(repo, "package.json", '{"scripts": {"dev": "vite"}}\n')
    _note(repo, "Nothing to deploy until `package.json#scripts.build`.")
    _commit(repo)
    _write(repo, "package.json", '{"scripts": {"dev": "vite", "build": "vite build"}}\n')
    _commit(repo, blocked=True)
    assert "package.json#scripts.build: exists now" in capsys.readouterr().out


# --- names that arrive ---

def test_a_name_arrives_while_another_file_is_broken(repo):
    _write(repo, "src/pkg/c.py", "def odd():\n    return 1\n")
    _note(repo, "Uses `odd()` and `later()`.")
    _commit(repo)
    _write(repo, "src/pkg/c.py", "def odd(:\n    return 1\n")
    _commit(repo)
    _write(repo, "src/pkg/d.py", "def later():\n    return 1\n")
    _commit(repo)
    assert _targets(repo) == {"src/pkg/c.py#odd", "src/pkg/d.py#later"}


def test_one_of_two_files_is_deleted(repo):
    for d in ("a", "b"):
        _write(repo, f"{d}/web/style.css", f"/* {d} */\n")
    _note(repo, "Colours are in `web/style.css`.")
    _commit(repo)
    assert _targets(repo) == set()
    _git(repo, "rm", "-q", "b/web/style.css")
    _commit(repo)
    assert _targets(repo) == {"a/web/style.css"}


def test_binding_what_arrives_is_no_ack_by_hand(repo):
    _note(repo, "Uses `later()` and `last()`.")
    _commit(repo)
    for n in ("later", "last"):
        _write(repo, f"src/pkg/{n}.py", f"def {n}():\n    return 1\n")
        _commit(repo)
    assert len(_targets(repo)) == 2 and _stamp(repo).acks == 0


def test_an_ambiguous_word_stays_on_the_list(repo):
    for f in ("b", "c"):
        _write(repo, f"src/pkg/{f}.py", "def run():\n    return 1\n")
    _note(repo, "`foo()` starts `run`.")
    _commit(repo)
    listed = lambda: [c.ambiguous for c in coverage.coverage(repo, V) if c.note == "N.md"][0]
    assert listed() and _stamp(repo).ambiguous == ["run"]
    _sub(repo, "src/pkg/a.py", "c1", "c2")
    _commit(repo)
    assert listed() and _stamp(repo).ambiguous == ["run"]


def test_verify_as_json_has_what_the_text_has(repo, capsys):
    _note(repo, "Uses `later()`.")
    _commit(repo)
    _write(repo, "src/pkg/d.py", "def later():\n    return 1\n")
    _note(repo, "Uses `foo()`.", "Past.md")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "past the gate")
    capsys.readouterr()
    assert _verify("--json") == 0
    out = {r["note"]: r for r in json.loads(capsys.readouterr().out)}
    assert out["N.md"]["waiting"] == ["later()"] and out["Past.md"]["reasons"] == ["never-stamped"]
