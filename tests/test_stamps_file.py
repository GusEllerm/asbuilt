"""P37: the stamps file holds the stamps still in use, and survives branches being merged."""

import json
import shutil
import subprocess

import pytest

from asbuilt import affected as af, check as ck, drift_io, install, stamp as stp, stamps as st
from asbuilt.hooks import pre_commit

needs_drift = pytest.mark.skipif(shutil.which("drift") is None, reason="drift not installed")


def _s(note: str, h: str, when: str, sig: str = "ab") -> st.Stamp:
    return st.Stamp(note, f"sha256:{h}", {"p.py#T": st.Binding(sig)}, {}, [], when, "me", st.INITIAL)


def _git(repo, *a, check=True):
    return subprocess.run(["git", "-C", str(repo), *a], check=check, capture_output=True, text=True).stdout


def _notes(vault) -> list[str]:
    return [json.loads(l)["note"] for l in st.stamps_path(vault).read_text().splitlines() if l]


def test_a_new_stamp_replaces_the_notes_earlier_ones_and_keeps_note_order(tmp_path):
    for s in (_s("b.md", "1", "2026-01-01T00:00:00Z"), _s("d.md", "1", "2026-01-01T00:00:00Z"),
              _s("a.md", "1", "2026-01-02T00:00:00Z"), _s("c.md", "1", "2026-01-02T00:00:00Z"),
              _s("b.md", "2", "2026-01-03T00:00:00Z")):
        st.put(tmp_path, s)
    assert _notes(tmp_path) == ["a.md", "b.md", "c.md", "d.md"]
    assert st.load(tmp_path).latest("b.md").note_hash == "sha256:2"
    st.forget(tmp_path, "c.md")
    assert _notes(tmp_path) == ["a.md", "b.md", "d.md"]


def test_time_decides_which_stamp_is_the_latest_not_the_order_in_the_file(tmp_path):
    new, old = _s("a.md", "new", "2026-02-01T00:00:00Z"), _s("a.md", "old", "2026-01-01T00:00:00Z")
    p = st.stamps_path(tmp_path)
    p.parent.mkdir()
    p.write_text(new.to_json() + "\n" + old.to_json() + "\n")  # a union merge can leave them this way round
    assert st.load(tmp_path).latest("a.md").note_hash == "sha256:new"


@pytest.mark.parametrize("union", [True, False])  # a pull request on GitHub ignores merge=union
def test_two_branches_that_stamp_neighbouring_notes_merge_without_conflict(tmp_path, union):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@t"); _git(tmp_path, "config", "user.name", "t")
    vault = tmp_path / "vault"
    if union:
        install.install_attributes(vault / ".asbuilt", install.Writer(tmp_path))
    for n in ("a.md", "b.md"):
        st.put(vault, _s(n, "1", "2026-01-01T00:00:00Z"))
    _git(tmp_path, "add", "-A"); _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "checkout", "-qb", "other")
    st.put(vault, _s("a.md", "other", "2026-01-02T00:00:00Z"))
    _git(tmp_path, "commit", "-qam", "stamp a")
    _git(tmp_path, "checkout", "-q", "main")
    st.put(vault, _s("b.md", "main", "2026-01-03T00:00:00Z"))
    _git(tmp_path, "commit", "-qam", "stamp b")
    _git(tmp_path, "merge", "-q", "other")  # raises on a conflict
    merged = st.load(vault)
    assert merged.latest("a.md").note_hash == "sha256:other" and merged.latest("b.md").note_hash == "sha256:main"


def test_compact_keeps_what_the_lock_matches_and_drops_deleted_notes(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "a.md").write_text("# A\n")
    h = st.note_hash("# A\n").removeprefix("sha256:")
    lines = [_s("a.md", h, "2026-01-01T00:00:00Z", "old"), _s("a.md", h, "2026-01-02T00:00:00Z", "locked"),
             _s("a.md", h, "2026-01-03T00:00:00Z", "newest"), _s("gone.md", "1", "2026-01-01T00:00:00Z")]
    p = st.stamps_path(vault)
    p.parent.mkdir()
    p.write_text("".join(s.to_json() + "\n" for s in lines))
    assert st.compact(vault, {("vault/a.md", "p.py#T"): "locked"}, "vault") == (4, 2)
    assert [s.bindings["p.py#T"].sig for s in st.load(vault).for_note("a.md")] == ["locked", "newest"]
    assert st.compact(vault, {("vault/a.md", "p.py#T"): "newest"}, "vault") == (2, 1)


@needs_drift
def test_rebind_records_nothing_when_nothing_changed(mini_repo):
    stp.stamp(mini_repo, "vault", "Modules/a.md", by="test")
    before = st.stamps_path(mini_repo / "vault").read_bytes()
    assert stp.rebind(mini_repo, "vault", reason="again") == ([], [], [], 1, {})
    assert st.stamps_path(mini_repo / "vault").read_bytes() == before


@needs_drift
def test_the_gate_forgets_deleted_and_renamed_notes(mini_repo, monkeypatch):
    for n in ("Modules/a.md", "Concepts/idea.md"):
        stp.stamp(mini_repo, "vault", n, by="test")
    _git(mini_repo, "add", "-A"); _git(mini_repo, "commit", "-qm", "stamps")
    _git(mini_repo, "mv", "vault/Modules/a.md", "vault/Modules/a-new.md")
    _git(mini_repo, "rm", "-q", "vault/Concepts/idea.md")
    monkeypatch.chdir(mini_repo)
    assert pre_commit.main() == 0
    assert {d for d, _ in drift_io.lock(mini_repo)} == {"vault/Modules/a-new.md"}
    assert {r.note: r.state for r in af.verify(mini_repo, "vault")} == {"Modules/a-new.md": ck.FRESH}
    _git(mini_repo, "commit", "-qm", "moved")
    assert _git(mini_repo, "status", "--porcelain", "-uno") == ""  # the lock and the stamps were staged with it
