"""Step 4: the briefing (P47), the scaffold (P48) and claims that expire (P49)."""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace

import pytest

from asbuilt import audit as au, brief as br, checker as ck, cli, config, drift_io, gitx, hooks, install, scaffold, staged, stamp as stp, stamps as st, vault as vt
from asbuilt.checker import ReportDisposition as Is
from asbuilt.hooks import session_start
from asbuilt.workspace import RecordStore
from asbuilt.writer import SetupError
from _helpers import STAMPS, V, _ack, _commit, _git, _state, _sub, _verify, clone, template


def _write(r, rel, text):
    p = r / V / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _part(out, title):
    """The lines under the heading that starts with `title`, the heading included."""
    out = "\n" + out
    assert f"\n## {title}" in out, out
    return f"## {title}" + out.split(f"\n## {title}", 1)[1].split("\n## ", 1)[0]


def _said(b):
    """What a brief has so far, one part after the other."""
    return "\n".join(l for p in b.parts for l in (f"## {p.heading}", *p.lines, ""))


HOME = """---
summary: "Entry point: what the shop is and where it stands."
---
# The Shop

## Current status

*As of 2026-12-01.*

- **Carts work**, see [[Carts#How it works|the cart note]].
- **Payments** are next.

## Reading order for a fresh agent

1. [[A]], the rules.
2. [[Decision Log]]
3. [[Design/Carts|Carts]]
"""
LOG = """# Decision Log

## Accepted (user)

| Date | Decision |
|---|---|
| 2026-11-01 | D1: carts live in a cookie |
| 2026-11-02 | D2: no accounts |

## Proposed (agent, awaiting the user)

| Date | Proposal |
|---|---|
| 2026-11-03 | ~~P1~~ withdrawn |
| 2026-11-04 | P2: pay by invoice |
"""


@pytest.fixture(scope="module")
def _shop_made(_repo_made, tmp_path_factory):
    with template(tmp_path_factory.mktemp("made") / "shop", cwd=True) as r:
        clone(_repo_made, r)
        _write(r, "Home.md", HOME)
        _write(r, "Decision Log.md", LOG)
        _write(r, "Design/Carts.md", "---\nsummary: How a cart is kept.\n---\n# Carts\n\n`foo()` keeps it.\n")
        _write(r, "Sessions/2026-12-01 Carts.md", "---\nasbuilt: snapshot\n---\n# Carts\n\nBuilt the carts. More text.\n\n## Next\n\n- Payments.\n- Tests.\n")
        _write(r, "Sessions/2026-11-20 Start.md", "---\nasbuilt: snapshot\n---\n# Start\n\nStarted.\n")
        _commit(r)
    return r


@pytest.fixture
def shop(_shop_made, tmp_path, monkeypatch):
    r = clone(_shop_made, (tmp_path / "r").resolve())
    monkeypatch.chdir(r)
    return r


def test_a_brief_says_where_things_stand(shop):
    _sub(shop, "src/pkg/a.py", "# c1", "# c2")
    _commit(shop)
    out = br.brief(shop, V)
    assert out.startswith("# The Shop: brief, ") and "Entry point: what the shop is" in out
    assert "On `main`, nothing uncommitted" in out
    status = _part(out, "Status, from docs/vault/Home.md (written ")
    assert "today)" in status and "**Carts work**, see [[Carts]]." in status
    assert "Since that status: 1 commit to the code" in out
    log = _part(out, "Newest session log")
    assert "Sessions/2026-12-01 Carts.md (2026-12-01" in log and "- Built the carts." in log and "- Next: Payments." in log
    decisions = _part(out, "Newest decisions")
    assert "D2: no accounts" in decisions and "Proposed (agent, awaiting the user): 1. Latest: 2026-11-04 — P2: pay by invoice" in decisions
    assert "|---" not in decisions and "Date — Decision" not in decisions
    assert "3 notes checked against the code" in _part(out, "Which notes to trust") and "2 dated records" in out
    read = _part(out, "Read next")
    assert read.index("vault/A.md") < read.index("Design/Carts.md") and "How a cart is kept." in read and "Decision Log" not in read
    assert len(out) // 4 < 1200 and "Upkeep" not in out


def test_a_brief_flags_a_note_whose_code_changed(shop, capsys):
    _sub(shop, "src/pkg/a.py", "return x", "return x + 1")
    assert cli.main(["brief"]) == 0
    out = capsys.readouterr().out
    assert "CHANGED  A.md (body)" in _part(out, "Which notes to trust") and "**CHANGED**" in _part(out, "Read next")
    assert "1 file uncommitted: src/pkg/a.py" in out


def test_a_brief_names_notes_acked_again_and_again(shop):
    for times in (br.MANY_ACKS - 1, br.MANY_ACKS):
        for note in ("A.md", "Design/Carts.md"):
            s = st.load(shop / V).latest(note)
            s.acks = times  # as `test_which_acks_count` gets there
            st.put(shop / V, s)
        told = "general claims with care: Design/Carts.md (5), A.md (5)" in _part(br.brief(shop, V), "Which notes to trust")
        assert told == (times == br.MANY_ACKS)
    stp.compact(shop, V)
    assert st.load(shop / V).latest("A.md").acks == 5
    _write(shop, "A.md", "# A\n\nNow uses `foo()` well.\n")
    _commit(shop)
    assert st.load(shop / V).latest("A.md").acks == 0


def test_which_acks_count(shop):
    for times in (1, 2):
        _sub(shop, "src/pkg/a.py", "return x", "return x + 1")
        _ack(shop, "A.md")
        _ack(shop, "Design/Carts.md")
        _commit(shop)
        _sub(shop, "src/pkg/a.py", "# c1", "# c1!")
        _commit(shop)  # the gate acks a changed comment by itself, and nobody looked
        assert {st.load(shop / V).latest(n).acks for n in ("A.md", "Design/Carts.md")} == {times}


@pytest.mark.unit
def test_acks_recorded_before_the_count_was_kept():
    hand, auto = (st.Stamp("A.md", "h", {}, {}, [], "t", "me", st.ACK, reason=r) for r in ("still right", "mechanical: moved"))
    other = st.Stamp("A.md", "older text", {}, {}, [], "t", "me", st.ACK, reason="fine")
    assert st.acked([other, hand, auto, other, hand], "h") == 2 and '"acks"' not in hand.to_json()


def test_a_brief_finds_the_newer_log_on_another_branch(shop):
    _git(shop, "checkout", "-qb", "side")
    _write(shop, "Sessions/2026-12-02 Payments.md", "# Payments\n\nHalf done.\n")
    _commit(shop)
    _git(shop, "checkout", "-q", "main")
    out = br.brief(shop, V)
    assert "Not merged here: `side`, 1 commit, last today; its session log: `git show 'side:docs/vault/Sessions/2026-12-02 Payments.md'`" in out


def test_what_is_no_log_on_another_branch_is_not_shown_as_its_log(shop):
    _git(shop, "checkout", "-qb", "side")
    for rel in ("Sessions/Templates/Session log.md", "Sessions/Zoo/Decisions.md", ".trash/Sessions/2026-12-09 Old.md"):
        _write(shop, rel, "# Not it\n")
    _commit(shop)
    _git(shop, "checkout", "-q", "main")
    assert "- Not merged here: `side`, 1 commit, last today\n" in br.brief(shop, V)
    _git(shop, "checkout", "-q", "side")
    _write(shop, "Sessions/2026-12-02 Payments.md", "# Payments\n")
    _commit(shop)
    _git(shop, "checkout", "-q", "main")
    assert "2 commits, last today; its session log: `git show 'side:docs/vault/Sessions/2026-12-02 Payments.md'`" in br.brief(shop, V)


@pytest.mark.parametrize("about, first", [(["src/pkg/a.py"], "vault/A.md"), (["how", "a", "cart", "is", "kept"], "Design/Carts.md"), (["bar()"], "vault/B.md")])
def test_a_brief_for_a_task(shop, about, first):
    read = _part(br.brief(shop, V, about), "Read for")
    assert first in read.split("\n")[1]


def test_a_brief_of_a_bare_vault(repo, capsys):
    out = br.brief(repo, V)
    assert out.startswith("# r: brief") and "Status" not in out and "2 notes checked" in out
    (repo / "drift.lock").unlink()
    assert "Not checked: drift.lock is missing" in br.brief(repo, V)
    assert cli.main(["brief", "--vault", "nope"]) == 2


def test_status_age_is_the_newest_line_in_it(shop):
    text = (shop / V / "Home.md").read_text()
    s = vt.find(text, vt.STATUS)
    assert (s.title, text.split("\n")[s.start - 1]) == ("Current status", "## Current status")
    ages = br.blame(shop, f"{V}/Home.md")
    assert len(ages) == len(text.rstrip("\n").split("\n")) and all(sha for _, sha in ages.values())
    _sub(shop, f"{V}/Home.md", "are next", "are under way")
    out = br.brief(shop, V)
    assert "(edited, not committed)" in out and "Since that status" not in out


def test_a_home_note_too_long_to_read_first_is_said_once(shop, capsys):
    _write(shop, "Home.md", HOME + "word " * 2100)
    capsys.readouterr()
    _commit(shop)
    assert "Home.md is 2,1" in capsys.readouterr().out
    _write(shop, "Home.md", HOME + "word " * 2200)
    _commit(shop)
    assert "more than a fresh agent" not in capsys.readouterr().out
    assert "more than a fresh agent" not in br.brief(shop, V)  # the commit's business, not that of who starts work


# --- a vault with names of its own

OWN = {"home": "docs/Front page.md", "decision_log": "docs/adr/Log.md", "sessions_dir": "docs/journal/", "templates_dir": "docs/forms", "home_max_words": 60}


def _own(r, **memory):
    (r / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "memory": {**OWN, **memory}}))


def test_a_brief_of_a_vault_with_names_of_its_own(repo):
    _write(repo, "docs/Front page.md", HOME.replace("The Shop", "The Stall") + "4. [[Log]]\n5. [[journal]]\n6. [[Decisions]]\n")
    _write(repo, "docs/adr/Log.md", LOG)
    _write(repo, "docs/journal/2026-12-02 Pay.md", "# Pay\n\nIt pays.\n")
    _write(repo, "docs/journal/journal.md", "# journal\n\n" + "What goes in here. " * 40)
    _write(repo, "docs/forms/Form.md", "# Form\n\n`foo()`\n")
    for usual in ("Home.md", "Decisions.md", "Sessions/2026-12-03 No.md"):  # and what has a usual name is a note like others
        _write(repo, usual, "# Usual\n\n## Status\n\nNo.\n")
    _own(repo)
    _commit_on(repo, "2026-12-03")
    out = br.brief(repo, V)
    assert out.startswith("# The Stall: brief") and "no note there" not in out
    assert f"## Status, from {V}/docs/Front page.md (written 2026-12-03" in out and f"## Newest decisions, from {V}/docs/adr/Log.md" in out
    assert f"## Newest session log: {V}/docs/journal/2026-12-02 Pay.md" in out and "Form.md" not in out
    read = _part(out, "Read next")
    assert "vault/Decisions.md" in read and "Log.md" not in read and "journal.md" not in read
    _git(repo, "checkout", "-qb", "side")
    _write(repo, "docs/journal/2026-12-04 More.md", "# More\n")
    _commit_on(repo, "2026-12-04")
    _git(repo, "checkout", "-q", "main")
    now = br.dt.datetime(2026, 12, 5).timestamp()
    assert f"git show 'side:{V}/docs/journal/2026-12-04 More.md'" in br.Brief(repo, V, now=now).render()


def test_a_setting_that_leads_nowhere_is_said(shop):
    (shop / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "memory": {"home": "Hom.md", "sessions_dir": "Logs"}}))
    out = br.brief(shop, V)
    assert "- config.json says that `memory.home` is `Hom.md`, and the vault has no note there." in out and "`memory.sessions_dir` is `Logs`" in out
    assert "Status" not in out and "session log" not in out and "D2: no accounts" in out  # and no other note stands in for it


def test_the_gate_measures_the_home_note_that_the_commit_names(repo, capsys):
    def commit(words, **memory):
        _own(repo, **memory)
        _write(repo, "docs/Front page.md", "word " * words)
        capsys.readouterr()
        _commit(repo)
        return "more than a fresh agent" in capsys.readouterr().out
    assert not commit(5000, home_max_words=0) and not commit(50) and not commit(70, home_max_words=0)
    assert not commit(60) and commit(61) and not commit(62)  # said once
    assert not commit(50) and commit(2001, home_max_words=2000)
    _write(repo, "Home.md", "word " * 3000)  # a note like others here
    _commit(repo)
    assert "more than a fresh agent" not in capsys.readouterr().out
    _write(repo, "docs/Front page.md", "word " * 10)
    _commit(repo)
    _own(repo, home_max_words=0)  # not staged, so it isn't what the commit goes by
    _write(repo, "docs/Front page.md", "word " * 2100)
    _commit(repo, f"{V}/docs/Front page.md")
    assert f"{V}/docs/Front page.md is 2,100 words" in capsys.readouterr().out


# --- how old things are, and what is left out

def _commit_on(r, day, message="x"):
    """A commit written on that day, past the gate."""
    _git(r, "add", "-A")
    subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message, "--date", f"{day}T12:00"],
                   check=True, env=os.environ | {"GIT_COMMITTER_DATE": f"{day}T12:00"})


def _code(r, text):
    (r / "src/pkg/a.py").write_text((r / "src/pkg/a.py").read_text() + f"# {text}\n")


def _home(*entries):
    return "# The Shop\n\n## Status\n\n" + "\n".join(entries) + "\n"


def _clone(r, to, *how):
    subprocess.run(["git", "clone", "-q", *how, f"file://{r}", str(to)], check=True, capture_output=True)
    return to


def test_a_shallow_clone_claims_no_dates_it_cannot_know(repo, tmp_path):
    _write(repo, "Home.md", _home("- Carts work."))
    _write(repo, "Decision Log.md", "# Decision Log\n\n- D1: undated\n- D2: undated\n")
    _write(repo, "Sessions/Start.md", "# Start\n\nStarted.\n")
    _commit_on(repo, "2026-01-01")
    _code(repo, "one")
    _commit_on(repo, "2026-01-02")
    _git(repo, "branch", "old", "HEAD~1")
    full = br.brief(repo, V)
    assert "written 2026-01-01" in full and "- 2026-01-01: D2" in full and "Sessions/Start.md (2026-01-01" in full and "in the last 15" in full
    out = br.brief(_clone(repo, tmp_path / "one", "--depth", "1", "--no-single-branch"), V)
    assert "This is a shallow clone" in out and "git fetch --unshallow" in out and "(age unknown)" in out and "- Carts work." in out
    for guess in ("2026-01-0", "Since that status", "Newest session log", "Newest decisions", "Not merged", "in the last 15"):
        assert guess not in out
    _code(repo, "two")
    _commit_on(repo, "2026-01-03")
    out = br.brief(_clone(repo, tmp_path / "two", "--depth", "2"), V)
    assert "It may be out of date: at least 1 commit to the code came after it." in out and "2026-01-03 x" in out and "2026-01-02" not in out


def test_a_status_says_when_the_code_has_moved_on(repo):
    _write(repo, "Home.md", _home("- Carts work."))
    _commit(repo)
    assert "out of date" not in br.brief(repo, V)
    _code(repo, "one")
    _commit(repo)
    assert _part(br.brief(repo, V), "Status").split("\n")[1] == "- **It may be out of date: 1 commit to the code came after it.**"


def test_the_merge_that_brought_a_status_did_not_come_after_it(repo):
    _write(repo, "Home.md", _home("- Nothing works."))
    _commit_on(repo, "2026-01-01")
    _git(repo, "checkout", "-qb", "carts")
    _code(repo, "carts")
    _write(repo, "Home.md", _home("- Carts work."))
    _commit_on(repo, "2026-01-02")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "carts", "-m", "Merge carts")
    assert "No commit has changed anything but notes." in _part(br.brief(repo, V), "Since that status")
    _git(repo, "checkout", "-qb", "pay", "carts")
    _write(repo, "Home.md", _home("- Payments work."))
    _commit_on(repo, "2026-01-03")
    (repo / "after.py").write_text("x = 1\n")
    _commit_on(repo, "2026-01-04", "on the branch, later")
    _git(repo, "checkout", "-q", "main")
    (repo / "main.py").write_text("x = 1\n")
    _commit_on(repo, "2026-01-04", "on main, meanwhile")
    _git(repo, "merge", "-q", "--no-ff", "pay", "-m", "Merge pay")
    since = _part(br.brief(repo, V), "Since that status: ")
    assert "on the branch, later" in since and "on main, meanwhile" in since and "Merge pay" not in since


def test_a_rebase_writes_nothing(repo):
    _write(repo, "Home.md", _home("- Carts work."))
    _write(repo, "Sessions/Start.md", "# Start\n\nStarted.\n")
    _commit_on(repo, "2026-01-01")
    _git(repo, "commit", "-q", "--amend", "--no-edit")
    out = br.brief(repo, V)
    assert "(written 2026-01-01" in out and "Sessions/Start.md (2026-01-01" in out


# --- which decisions, and which files

def _decisions(r, text):
    """What a brief says of such a log. It asks git only for the age of rows without a date."""
    _write(r, "Decision Log.md", "# Decision Log\n\n" + text)
    b = br.Brief(r, V)
    b.decisions()
    return _part(_said(b), "Newest decisions").strip().split("\n")[1:]


@pytest.mark.unit
@pytest.mark.parametrize("log", [
    "- 2026-01-01: D1\n- 2026-02-01: D2\n- 2026-02-01: D3\n- 2026-03-01: D4\n",
    "- 2026-03-01: D4\n- 2026-02-01: D3\n- 2026-02-01: D2\n- 2026-01-01: D1\n",
    "| Date | What |\n|---|---|\n| 2026-02-01 | D2 |\n| 2026-02-01 | D3 |\n| 2026-03-01 | D4 |\n\nWords.\n",
    "## 2026-03-01 — D4\n\n- why\n\n## 2026-02-01: D3\n\n## 2026-02-01 D2\n",
    "## 2026-02-01\n\nD2\n\n- D3\n\n## 2026-03-01\n\nD4\n\n## About\n\n- how to add one\n"])
def test_the_newest_decisions_by_their_own_dates(tmp_path, log):
    assert _decisions(tmp_path, log) == ["- 2026-03-01: D4", "- 2026-02-01: D3", "- 2026-02-01: D2"]


@pytest.mark.unit
@pytest.mark.parametrize("row, shown", [
    ("- **2026-03-01 — Use X.** It is quick.", "**Use X.** It is quick."), ("- **D4** (2026-03-01): use X", "D4: use X"),
    ("| D4 | 2026-03-01 | use X |", "D4: use X"), ("| D4 | use X | 2026-03-01 |", "D4 — use X"),
    ("### D4: use X (2026-03-01)", "D4: use X"), ("- 2026-03-01: use X until 2027-01-01", "use X until 2027-01-01")])
def test_a_decision_is_shown_with_its_date_once(tmp_path, row, shown):
    assert _decisions(tmp_path, row + "\n") == [f"- 2026-03-01: {shown}"]


def test_a_decision_without_a_date_has_that_of_its_commit(repo):
    said = lambda n: _part(br.brief(repo, V), "Newest decisions").strip().split("\n")[1:]
    for day, rows, shown in (("2026-01-02", 2, 2), ("2026-01-03", 5, 3)):
        _write(repo, "Decision Log.md", "# Decision Log\n\n" + "".join(f"- D{i}\n" for i in range(rows)))
        _commit_on(repo, day)
        assert len(said(rows)) == shown and said(rows)[0] == f"- {day}: D{rows - 1}"
    _write(repo, "Home.md", _home("- Carts work."))
    _commit_on(repo, "2026-01-01")
    assert len(said(5)) == 5  # all newer than the status


@pytest.mark.unit
def test_the_latest_open_question_and_what_was_decided(tmp_path):
    log = "## Open\n\n- 2026-03-01: newest question\n- 2026-01-01: oldest question\n\n## 2026-02-01 — Open source it\n"
    assert _decisions(tmp_path, log) == ["- 2026-02-01: Open source it", "- Open: 2. Latest: 2026-03-01 — newest question"]


@pytest.mark.unit
def test_a_dated_section_of_a_table_is_no_decision(tmp_path):
    log = ("## Accepted\n\n| ID | Date | Decision |\n|---|---|---|\n| D1 | 2026-03-01 | Use postgres |\n| D2 | 2026-03-02 | No accounts |\n\n"
           "## Proposed (awaiting review)\n\n| ID | Date | Plan |\n|---|---|---|\n| P1 | 2026-01-01 | A plan |\n\n"
           "## Also proposed\n\n| ID | Date | Plan |\n|---|---|---|\n| P2 | 2026-01-02 | Another |\n\n"
           "## Open for the user (2026-03-05)\n\n- 2026-03-04: Which region?\n")
    said = _decisions(tmp_path, log)
    assert said[:2] == ["- 2026-03-02: D2: No accounts", "- 2026-03-01: D1: Use postgres"]
    assert said[2] == "- Open for the user (2026-03-05): 1. Latest: 2026-03-04 — Which region?"  # the newest section first
    assert said[3:] == ["- Also proposed: 1. Latest: 2026-01-02 — P2: Another"]


@pytest.mark.unit
def test_the_decision_log_nearest_the_top(tmp_path):
    for folder in (".trash", "Archive"):
        _write(tmp_path, f"{folder}/Decision Log.md", "# Decision Log\n\n- 2026-04-01: dropped\n")
    assert _decisions(tmp_path, "- 2026-03-01: kept\n") == ["- 2026-03-01: kept"]


def test_a_session_log_in_a_folder_of_its_month(repo):
    _write(repo, "Sessions/2026-01-01 Start.md", "# Start\n\nStarted.\n")
    _write(repo, "Sessions/2026-02/2026-02-01 Carts.md", "# Next: the carts\n\nHalf done. The rest waits.\n\n- A detail.\n\n## Left to do\n\n- The other half.\n")
    _write(repo, "Sessions/2026-02/2026-02.md", "# February\n")
    _commit(repo)
    log = _part(br.brief(repo, V), "Newest session log: docs/vault/Sessions/2026-02/2026-02-01 Carts.md").strip().split("\n")[1:]
    assert log == ["- Half done. The rest waits.", "- Left to do: The other half."]


# --- the checkout

def test_a_squashed_branch_is_not_waiting_to_be_merged(repo):
    _git(repo, "checkout", "-qb", "carts")
    _code(repo, "carts")
    _git(repo, "commit", "-qam", "carts")
    _git(repo, "checkout", "-q", "main")
    assert "Not merged here: `carts`" in br.brief(repo, V)
    _git(repo, "merge", "-q", "--squash", "carts")
    _git(repo, "commit", "-qm", "carts (#1)")
    (repo / "later.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "later")
    assert "Not merged" not in br.brief(repo, V)


def test_a_branch_is_ahead_of_what_the_remote_has(repo, tmp_path):
    clone = _clone(repo, tmp_path / "c")
    _code(repo, "later")
    _git(repo, "commit", "-qam", "later")
    _git(clone, "fetch", "-q")
    _git(clone, "checkout", "-q", "--no-track", "-b", "pay", "origin/main")
    assert "ahead of" not in br.brief(clone, V)
    (clone / "pay.py").write_text("x = 1\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-qm", "pay")
    assert "This branch is 1 commit ahead of `origin/main`." in br.brief(clone, V)  # the `main` here is older


def test_staged_files_before_the_first_commit(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _write(tmp_path, "Home.md", _home("- Nothing yet."))
    _write(tmp_path, "Sessions/Start.md", "# Start\n\nStarted.\n")
    _git(tmp_path, "add", "-A")
    out = br.brief(tmp_path, V)
    assert "2 files uncommitted: " in out and "(not committed)" in out and "1970" not in out


def test_a_brief_during_a_merge_conflict(repo):
    lock = (repo / "drift.lock").read_text()
    (repo / "drift.lock").write_text("<<<<<<< HEAD\n" + lock + "=======\n>>>>>>> side\n")
    out = br.brief(repo, V)
    assert "Not checked: drift.lock can't be read" in out
    assert "vault/A.md" in _part(br.brief(repo, V, ["uses", "foo"]), "Read for")


# --- which notes to trust, and which to read

def test_every_note_is_counted_once(repo):
    _write(repo, "Old.md", "---\nasbuilt: snapshot\n---\n# Old\n\nIt was so.\n")
    _write(repo, "Prose.md", "# Prose\n\nWords.\n")
    _write(repo, "Templates/Note.md", "---\nasbuilt: snapshot\n---\n# {{title}}\n")
    trust = lambda: _part(br.brief(repo, V), "Which notes to trust").strip().split("\n")[1:]
    assert trust() == ["- 2 notes checked against the code since it last changed.", "- 1 dated record of what was true then.",
                       "- 1 not bound to code, so nothing checks it."]  # the record has no stamp yet
    _commit(repo)
    assert trust()[1:] == ["- 1 dated record of what was true then.", "- 1 not bound to code, so nothing checks it."]
    for note in ("A.md", "B.md"):
        _sub(repo, f"{V}/{note}", "Uses", "Now uses")
    assert trust()[0] == "- 2 notes edited since the last check: A.md, B.md" and len(trust()) == 3
    _git(repo, "checkout", "-q", V)
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _sub(repo, "src/pkg/a.py", "return y", "return y + 1")
    assert trust()[0] == "- 2 notes naming code that has changed since, so read the code instead:"


def _trust(b, audit):
    b.parts = []
    b.trust(audit)
    return _said(b).strip().split("\n")[1:]


@pytest.mark.unit
def test_a_brief_says_something_of_every_note_whatever_the_check_says(tmp_path):
    """A note that was a dated record, and one that drift says nothing about, were in none of the lines."""
    _write(tmp_path, "N.md", "# T\n")
    b = br.Brief(tmp_path, V)
    checked, nothing = "- 1 note checked against the code since it last changed.", "- No note is bound to code, so nothing checks what they say about it."
    found, edited = "- 1 note bound as found, and never checked by anybody: N.md", "- 1 note edited since the last check: N.md"
    undated = "- 1 note stamped as a dated record and no longer one, so nothing checks it until `asbuilt ack` does: N.md"
    as_found, by_hand = (st.Stamp("N.md", "h", {}, {}, [], "t", "me", st.ACK, reason=why) for why in (st.FOUND, "still right"))
    says = {  # disposition → (reasons, stamp, what the brief says)
        Is.FRESH: ([], by_hand, checked), Is.FOUND_UNCHECKED: ([], as_found, found), Is.BENIGN: ([], by_hand, checked),
        Is.ACTIONABLE: ([], by_hand, "- 1 note naming code that has changed since, so read the code instead:"),
        Is.UNPARSED: ([f"{ck.PARSE_ERROR}: a.py"], by_hand, "- Not checked, because a.py can't be parsed: N.md"),
        Is.EDITED_UNCOMMITTED: ([ck.EDITED], by_hand, edited), Is.UNCOVERED: ([ck.EDITED], by_hand, edited), Is.UNBOUND: ([ck.UNBOUND], by_hand, nothing),
        Is.SNAPSHOT: ([], None, nothing),  # `test_every_note_is_counted_once` has dated records: the settings or the note itself say so
        Is.UNKNOWN: (["doc-not-in-drift-output"], by_hand, "- 1 note of which the check can't say anything (`asbuilt verify` says why): N.md")}
    assert says.keys() == set(Is) - {Is.CHECKER_ERROR}
    says = [(kind, *rest) for kind, rest in says.items()] + [  # the same dispositions, for other reasons
        (Is.BENIGN, [], as_found, found),  # a comment changed, and still nobody has read the note
        (Is.UNCOVERED, [ck.WAS_DATED], by_hand, undated), (Is.EDITED_UNCOMMITTED, [ck.WAS_DATED], by_hand, edited)]  # the commit stamps the second
    for kind, reasons, stamp, line in says:
        report = ck.Report("N.md", ck.CHANGED if kind is Is.ACTIONABLE else ck.UNKNOWN, reasons, stamp=stamp)
        assert [l for l in _trust(b, au.VaultAudit([report], {"N.md": kind})) if l.startswith("- ")] == [line], kind


ONE, TWO = "R\u00e9sum\u00e9", "Re\u0301sume\u0301"  # the same name to a Mac, and to whoever reads it


@pytest.mark.unit
@pytest.mark.parametrize("disk, records", [(TWO, ONE), (ONE, TWO)])
def test_a_note_is_the_one_in_the_records_in_either_unicode_form(tmp_path, disk, records):
    """macOS keeps a name as it was typed, and git has it composed. Such a note was "not bound to code", though the check had it as fresh."""
    _write(tmp_path, f"{disk}.md", "# T\n")
    b = br.Brief(tmp_path, V, ["src/a.py"])
    note, by_hand = f"{records}.md", st.Stamp(f"{records}.md", "h", {}, {}, [], "t", "me", st.ACK, reason="still right")
    for kind, reasons, stamp, line in (
            (Is.FRESH, [], by_hand, "- 1 note checked against the code since it last changed."),
            (Is.BENIGN, [], replace(by_hand, reason=st.FOUND), f"- 1 note bound as found, and never checked by anybody: {disk}.md"),
            (Is.UNCOVERED, [ck.WAS_DATED], by_hand, "- 1 note stamped as a dated record and no longer one, so nothing checks it until `asbuilt ack` "
                                                    f"does: {disk}.md")):
        assert _trust(b, au.VaultAudit([ck.Report(note, ck.UNKNOWN, reasons, stamp=stamp)], {note: kind}, ack_counts={note: 7})) == [
            line, f"- Acked 5 times or more since anyone edited them, so read their general claims with care: {disk}.md (7)"], kind
    b.trust(au.VaultAudit([ck.Report(note, ck.CHANGED, stamp=by_hand)], {note: Is.ACTIONABLE}))
    b.bind({(f"{V}/{note}", "src/a.py#foo"): "sig", (f"{V}/Gone.md", "src/a.py"): "sig", ("docs/other/X.md", "src/a.py"): "sig"})
    assert b.bindings == [(f"{disk}.md", "src/a.py#foo"), ("Gone.md", "src/a.py")]
    b.parts = []
    b.reading()
    assert b.parts[0].lines[0] == f"- `{V}/{disk}.md` (~1 tokens) **CHANGED**"


def test_a_note_with_an_accent_in_its_name(repo, capsys):
    """All the way, with the name on the disk in the form that a Mac's own programs give it. On Linux git has it in that form too."""
    name = f"Sessions/{TWO}.md"
    _write(repo, name, "# R\n\nUses `foo()`.\n")
    newest = f"## Newest session log: {V}/{name}"
    assert newest in br.brief(repo, V)
    _git(repo, "add", "-A")
    assert newest in br.brief(repo, V)
    _commit(repo)
    in_git, = (p for p in gitx.paths(repo, "ls-files", "--", f"{V}/Sessions"))
    out = br.brief(repo, V, [ONE])
    assert "- 3 notes checked against the code since it last changed." in out and "not bound" not in out
    assert newest in out and f"- `{V}/{name}`" in _part(out, "Read for")
    _sub(repo, "src/pkg/a.py", "return x", "return x + 1")
    _commit(repo, blocked=True)
    capsys.readouterr()
    assert cli.main(["ack", "A.md", name, "-m", "still so"]) == 0  # as Tab completes it
    assert capsys.readouterr().out == f"acked and staged: A.md, {in_git.removeprefix(f'{V}/')}\n"
    _commit(repo)
    assert _verify() == 0 and {doc for doc, _ in drift_io.lock(repo)} == {f"{V}/A.md", f"{V}/B.md", in_git}
    assert hooks.in_vault(str(repo / V / name), repo, V) == in_git.removeprefix(f"{V}/")  # what the hook for a note that is read looks up
    for said in (["check", name], ["check", f"{V}/{name}"]):
        assert cli.main(said) == 0 and "is FRESH" in capsys.readouterr().out
    assert cli.main(["coverage", "--json"]) == 0
    assert {n["note"]: n["stamped"] for n in json.loads(capsys.readouterr().out)}[in_git.removeprefix(f"{V}/")] is True


@pytest.mark.unit
@pytest.mark.parametrize("typed, bound", [(TWO, ONE), (ONE, TWO)])
def test_a_code_file_with_an_accent_finds_the_notes_about_it(tmp_path, typed, bound):
    _write(tmp_path, "N.md", "# T\n")
    _write(tmp_path, "Other.md", "# T\n")
    for about in (f"src/{typed}.py", f"./src/{typed}.py", f"{tmp_path.resolve()}/src/{typed}.py", f"src/{typed}.py#foo", f"src/{typed}", "foo()"):
        b = br.Brief(tmp_path, V, [about])
        b.bind({(f"{V}/N.md", f"src/{bound}{'/a' if about.endswith(typed) else ''}.py#foo"): "sig", (f"{V}/Other.md", "src/b.py#bar"): "sig"})
        assert [n.rel for n in b.matching()] == ["N.md"], about


@pytest.mark.parametrize("damaged", [False, True])
def test_a_brief_reads_drift_lock_once_also_if_it_is_damaged(repo, monkeypatch, damaged):
    if damaged:
        (repo / "drift.lock").write_text("<<<<<<< ours\n")
    really, read = drift_io.parse_lock, []
    monkeypatch.setattr(drift_io, "parse_lock", lambda text: (read.append(text), really(text))[1])
    trust = _part(br.brief(repo, V), "Which notes to trust")
    assert len(read) == 1 and ("Not checked: drift.lock can't be read" in trust) is damaged


@pytest.mark.unit
def test_which_of_the_audits_findings_a_brief_repeats(tmp_path):
    for name in "ABC":
        _write(tmp_path, f"{name}.md", "# T\n")
    b = br.Brief(tmp_path, V)
    said = _trust(b, au.VaultAudit([ck.Report("A.md", ck.FRESH), ck.Report("Gone.md", ck.UNKNOWN, ["note-missing"])], {"A.md": Is.FRESH, "Gone.md": Is.UNKNOWN},
                                   unchecked=["B.md"], ack_counts={"A.md": br.MANY_ACKS, "B.md": br.MANY_ACKS - 1, "Gone.md": 9}))
    assert said == ["- 1 note checked against the code since it last changed.",
                    "- Acked 5 times or more since anyone edited them, so read their general claims with care: A.md (5)",
                    "- 2 not bound to code, so nothing checks them. `asbuilt stamp --all` binds those that name something (1)."]
    assert _trust(b, "drift is not there") == ["- Not checked: drift is not there. Treat what notes say about code as unverified."]


@pytest.mark.unit
def test_a_brief_says_if_a_pattern_leaves_the_home_note_or_the_decision_log_unchecked(tmp_path):
    """`new-vault` refuses such places. After an edit of config.json nothing said that `sessions_dir` holds the home note too."""
    for name in ("Home.md", "log/Start.md", "log/adr.md", "Decision Log.md", f"{TWO}.md"):
        _write(tmp_path, name, "# T\n\n## Status\n\n- Fine.\n")
    (tmp_path / ".asbuilt").mkdir()

    def says(globs, **memory):
        (tmp_path / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "snapshot_globs": globs, "memory": memory}))
        return [f"{what} {rel} {glob}" for what, rel, glob in br.Brief(tmp_path, V).unwatched()]
    assert says(["log/*"]) == says(["log/*"], home="Home.md", sessions_dir="log") == []
    assert says(["old/*", "log/*"], home="log/Start.md", decision_log="log/adr.md", sessions_dir="log") == [
        "the home note log/Start.md log/*", "the decision log log/adr.md log/*"]
    assert says(["Home*"]) == ["the home note Home.md Home*"]
    assert says([f"{ONE}*"], home=f"{ONE}.md") == [f"the home note {TWO}.md {ONE}*"]
    assert says(["Decision Log.md"]) == []  # as some vaults have it, on purpose
    assert says(["Decision*"], decision_log="Decision Log.md") == ["the decision log Decision Log.md Decision*"]
    _write(tmp_path, "Home.md", "---\nasbuilt: snapshot\n---\n# T\n")
    assert says([], home="Home.md") == []  # the note says so itself
    (tmp_path / V / "Home.md").unlink()
    _write(tmp_path, "A review.md", "# T\n\n## Status\n\n- Fine.\n")
    assert says(["A review*"]) == [] and br.Brief(tmp_path, V).home.rel == "A review.md"  # the first with a status, for want of another


def test_the_warning_about_a_home_note_that_nothing_checks(repo):
    _write(repo, "log/Start.md", "# Start\n\n## Status\n\n- Fine.\n")
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "snapshot_globs": ["log/*"], "memory": {"home": "log/Start.md"}}))
    assert ("- `snapshot_globs` in config.json has `log/*`, which makes the home note, `log/Start.md`, a dated record, so nothing checks what it says."
            in _part(br.brief(repo, V), "This checkout").split("\n"))


def test_a_brief_of_a_sparse_checkout_counts_the_notes_that_are_there(repo):
    """The check reads a complete copy, and so also the notes that this checkout leaves out."""
    for name in ("C", "Left/D", "Left/E"):
        _write(repo, f"{name}.md", "# N\n\n`foo()` too.\n")
    _commit_on(repo, "2026-01-01")
    _git(repo, "sparse-checkout", "set", "--no-cone", "/*", f"!/{V}/Left/")
    trust = _part(br.brief(repo, V), "Which notes to trust")
    assert "- 1 not bound to code, so nothing checks it. `asbuilt stamp --all` binds those that name something (1)." in trust


def test_a_brief_that_fails_leaves_no_copy_of_a_sparse_checkout(repo, tmp_path, monkeypatch):
    """The thread that checks ends with the command, and so can't be who tidies up."""
    _git(repo, "sparse-checkout", "set", "--no-cone", "/*", f"!/{V}/B.md")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    copies = lambda: [p.name for p in (tmp_path / "tmp").iterdir() if p.name.startswith("asbuilt-index-")]
    over = threading.Event()
    monkeypatch.setattr(au, "audit_vault", lambda *a, **kw: over.wait(60))  # no drift that still reads the copy while it is being removed

    def fails(self):
        assert len(copies()) == 1
        raise RuntimeError("no status")
    monkeypatch.setattr(br.Brief, "status", fails)
    try:
        with pytest.raises(RuntimeError, match="no status"):
            br.brief(repo, V)
        assert copies() == []
    finally:
        over.set()


def test_a_note_that_was_a_dated_record_is_not_passed_over(repo):
    """The settings called it one when it was stamped, so its stamp has nothing in it, and nothing said that it isn't checked."""
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "snapshot_globs": ["Old*"]}))
    for name in ("Old", "Older"):
        _write(repo, f"{name}.md", f"# {name}\n\n`foo()` was new.\n")
    _commit(repo)
    trust = lambda: _part(br.brief(repo, V), "Which notes to trust").strip().split("\n")[1:]
    assert trust() == ["- 2 notes checked against the code since it last changed.", "- 2 dated records of what was true then."]
    (repo / ".asbuilt/config.json").write_text(json.dumps({"vault": V, "snapshot_globs": ["Older*"]}))
    assert trust()[1:] == ["- 1 note stamped as a dated record and no longer one, so nothing checks it until `asbuilt ack` does: Old.md",
                           "- 1 dated record of what was true then."]
    assert cli.main(["ack", "Old.md", "-m", "still right"]) == 0
    assert trust()[0] == "- 3 notes checked against the code since it last changed." and len(trust()) == 2


def test_a_brief_loads_the_stamps_and_the_settings_once(repo, monkeypatch):
    """And `drift.lock`, however many notes there are, whether what to read next goes by the last commits or by a task."""
    for i in range(3):
        _write(repo, f"N{i}.md", f"# N{i}\n\nUses `foo()`.\n")
    _commit(repo)
    asked, stamps, settings, lock = [], st.load, config.load, drift_io.lock
    monkeypatch.setattr(st, "load", lambda *a, **kw: (asked.append("stamps"), stamps(*a, **kw))[1])
    monkeypatch.setattr(config, "load", lambda *a, **kw: (asked.append("settings"), settings(*a, **kw))[1])
    monkeypatch.setattr(drift_io, "lock", lambda *a, **kw: (asked.append("lock"), lock(*a, **kw))[1])
    for about, says in ([], "[1 of its files changed in the last 15 commits]"), (["src/pkg/a.py"], f"`{V}/N2.md`"):
        asked.clear()
        out = br.brief(repo, V, about)
        assert "5 notes checked" in out and says in out and sorted(asked) == ["lock", "settings", "stamps"]


@pytest.mark.parametrize("left_out", ["drift.lock", f"{V}/.asbuilt/"])
def test_a_sparse_checkout_without_the_records_has_the_same_brief(repo, left_out):
    """The check reads a complete copy. What to read next went by a `drift.lock` that wasn't there, and so by nothing."""
    said = lambda *about: br.brief(repo, V, list(about))
    whole = said(), said("src/pkg/a.py")
    assert f"- `{V}/A.md`" in _part(whole[0], "Read next") and f"- `{V}/A.md`" in _part(whole[1], "Read for")
    _git(repo, "sparse-checkout", "set", "--no-cone", "/*", f"!/{left_out}")
    assert not (repo / left_out).exists() and (said(), said("src/pkg/a.py")) == whole


@pytest.mark.parametrize("broken", ["<<<<<<< HEAD\n", None])
def test_a_brief_without_drift_lock_still_finds_the_notes_of_a_task(repo, broken, monkeypatch):
    if broken:
        (repo / "drift.lock").write_text(broken)
        assert "- No note's title" in _part(br.brief(repo, V, ["src/pkg/a.py"]), "Read for")  # none is known to be bound to it
    else:  # the check can't run, and the file is there all the same
        monkeypatch.setattr(au, "audit_vault", lambda *a, **kw: (_ for _ in ()).throw(au.CannotVerify("drift is not installed")))
        out = br.brief(repo, V, ["src/pkg/a.py"])
        assert "- Not checked: drift is not installed." in out and f"- `{V}/A.md`" in _part(out, "Read for")


def test_a_brief_without_what_the_check_needs(repo, capsys, monkeypatch):
    """The rest of it is worth having all the same."""
    def said():
        assert cli.main(["brief"]) == 0
        out = capsys.readouterr().out
        assert "On `main`" in out
        return [l for l in _part(out, "Which notes to trust").split("\n") if l.startswith("- ")]
    stamps = repo / STAMPS
    kept = {p: p.read_text() for p in (repo / "drift.lock", stamps)}
    for path, text, why in ((repo / "drift.lock", None, "drift.lock is missing"), (repo / "drift.lock", "<<<<<<< HEAD\n", "drift.lock can't be read"),
                            (stamps, None, "stamps.jsonl is missing"), (stamps, "<<<<<<< HEAD\n", "stamps.jsonl has a line that is no stamp")):
        path.unlink() if text is None else path.write_text(text)
        line, = said()
        assert line.startswith("- Not checked: ") and why in line and line.endswith("Treat what notes say about code as unverified."), line
        path.write_text(kept[path])
    for error in (drift_io.DriftMissing("drift is not installed"), drift_io.DriftStopped("drift check timed out")):
        monkeypatch.setattr(drift_io, "check_json", lambda *a, error=error, **kw: (_ for _ in ()).throw(error))
        assert said() == [f"- Not checked: {error}. Treat what notes say about code as unverified."]


def test_an_error_does_not_wait_for_the_check(repo, monkeypatch):
    """drift may take three minutes, and the brief said nothing until it was done."""
    begun, over = threading.Event(), threading.Event()
    monkeypatch.setattr(au, "audit_vault", lambda *a, **kw: (begun.set(), over.wait(60)))

    def fails(self):
        assert begun.wait(20)
        raise RuntimeError("no status")
    monkeypatch.setattr(br.Brief, "status", fails)
    start = time.monotonic()
    try:
        with pytest.raises(RuntimeError, match="no status"):
            br.brief(repo, V)
        assert time.monotonic() - start < 20
    finally:
        over.set()


def test_the_command_ends_with_its_error(repo, tmp_path):
    """Python waits for the threads of an executor when it ends, so there the error came at once and the command stayed."""
    slow, pid = tmp_path / "drift", tmp_path / "pid"
    slow.write_text(f"#!/bin/sh\necho $$ > '{pid}'\ntouch '{tmp_path / 'begun'}'\nexec sleep 25\n")  # `exec`: the sleep keeps that id
    slow.chmod(0o755)
    code = f"""if True:
        import time
        from pathlib import Path
        from asbuilt import brief as br, cli, gitx
        def fails(self):
            end = time.monotonic() + 10
            while not Path({str(tmp_path / "begun")!r}).exists() and time.monotonic() < end:
                time.sleep(0.02)
            raise gitx.GitError("no status")
        br.Brief.status = fails
        raise SystemExit(cli.main(["brief"]))"""
    start = time.monotonic()
    try:
        p = subprocess.run([sys.executable, "-c", code], cwd=repo, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=60,
                           env=os.environ | {"ASBUILT_DRIFT": str(slow)})
        took = time.monotonic() - start
    finally:  # nobody waits for it any more; after 25 seconds it is gone by itself, and its id may be another's
        if (tmp_path / "begun").exists() and time.monotonic() - start < 25:
            os.kill(int(pid.read_text()), signal.SIGTERM)
    assert p.returncode == 2 and p.stderr == "asbuilt: no status\n"
    assert (tmp_path / "begun").exists() and took < 20


def test_a_note_whose_code_does_not_parse_is_said_to_be_unchecked(repo):
    _sub(repo, "src/pkg/a.py", "return x", "return x +")
    trust = _part(br.brief(repo, V), "Which notes to trust")
    assert "- Not checked, because src/pkg/a.py can't be parsed: A.md, B.md" in trust and "not bound" not in trust


@pytest.mark.unit
@pytest.mark.parametrize("about, found", [
    (["how the store keeps the state of a card"], ["Relay.md"]), (["cardStates"], ["Relay.md"]), (["expire"], ["Expired.md"]),
    (["./.github/workflows/ci.yml"], ["CI.md"]), ([".github/workflows/"], ["CI.md"]), (["run()"], ["Relay.md", "CI.md"]), (["art"], [])])
def test_a_task_finds_its_note(tmp_path, about, found):
    _write(tmp_path, "CI.md", "# CI\n\n`.github/workflows/ci.yml` runs it.\n")
    _write(tmp_path, "Relay.md", "# Relay\n\nWhere each card's states are kept.\n")
    _write(tmp_path, "Expired.md", "# Expired\n\nIt started then.\n")
    _write(tmp_path, "Theory.md", "# Theory of the thing\n\nHow it is, and what the plan for it was.\n")
    bound = {"CI.md": ".github/workflows/ci.yml", "Relay.md": "src/relay.py#run"}
    (tmp_path / "drift.lock").write_text("version = 1\n" + "".join(
        f'\n[[bindings]]\ndoc = "{V}/{note}"\ntarget = "{code}"\nsig = "sig:0"\n' for note, code in bound.items()))
    b = br.Brief(tmp_path, V, about)
    b.bind(drift_io.lock(tmp_path))
    b.reading()
    assert [l.split("`")[1] for l in b.parts[0].lines if l.startswith("- `")] == [f"{V}/{n}" for n in found]


def _ranked(root, about, bound, limit=6, **notes):
    """(note, section) for each that a task finds, in a vault with these notes and bindings."""
    for name, text in notes.items():
        _write(root, f"{name}.md", text)
    b = br.Brief(root, V, about)
    b.bind({(f"{V}/{note}.md", code): "sig" for note, code in bound})
    assert b.matching(limit) == [h.note for h in b.matched(limit)]
    return [(h.note.rel.removesuffix(".md"), h.heading) for h in b.matched(limit)]


@pytest.mark.unit
def test_a_symbol_that_few_notes_are_bound_to_says_more_than_one_of_many(tmp_path):
    notes = {f"Hub{i}": f"# Hub{i}\n\nOne of many.\n" for i in range(8)} | {"Rare": "# Rare\n\nAlone.\n", "Words": "# Words\n\nIt is about the load, and about much else that is here.\n"}
    bound = [(f"Hub{i}", "src/a.py#Store") for i in range(8)] + [("Rare", "src/b.py#put_back")]
    assert _ranked(tmp_path, ["put_back() and Store"], bound, **notes)[0] == ("Rare", "")
    assert _ranked(tmp_path, ["the load of Store"], bound)[0] == ("Words", "Words")  # eight of ten have that symbol: it says little
    assert _ranked(tmp_path, ["the load of put_back()"], bound)[0] == ("Rare", "")
    assert len(_ranked(tmp_path, ["Store"], bound, limit=20)) == 8
    twice = [("Rare", "src/b.py#put_back"), ("Rare", "src/c.py#put_back"), ("Words", "src/b.py#put_back")]  # one name, counted once
    assert _ranked(tmp_path, ["put_back() load"], twice)[0] == ("Words", "Words")


@pytest.mark.unit
@pytest.mark.parametrize("others", [0, 15, 200])
def test_a_file_that_the_task_names_comes_before_any_symbols(tmp_path, others):
    """The more notes there are, the more a rare symbol says."""
    notes = {f"Other{i}": f"# Other{i}\n\nOne of many.\n" for i in range(others)} | {
        "File": "# File\n\nHere.\n", "Symbol": "# Symbol\n\nThere.\n", "Words": "# Words\n\nHow to render, to parse and to render again.\n"}
    bound = [("File", "src/a.py"), ("Symbol", "src/b.py#render"), ("Symbol", "src/b.py#parse"), ("Words", "src/b.py#render")]
    assert [n for n, _ in _ranked(tmp_path, ["src/a.py render"], bound, **notes)] == ["File", "Words", "Symbol"]
    assert [n for n, _ in _ranked(tmp_path, ["what do render() and parse() have to do with src/a.py"], bound)][0] == "File"


@pytest.mark.unit
@pytest.mark.parametrize("about, first", [
    (["src/shop/till.py"], ["Till", "Sale"]), (["./src/shop/till.py"], ["Till", "Sale"]), (["`src/shop/till.py`,"], ["Till", "Sale"]),
    (["src/shop/till.py#pay"], ["Sale"]), (["the price of a cart: `src/shop/till.py#pay()`."], ["Sale"]), (["src/shop/"], ["Till", "Sale", "Cart"]), (["src/shop"], ["Till", "Sale", "Cart"]),
    (["why does src/shop/till.py round the price of a cart"], ["Till", "Sale"]),
    (["the price of a cart (see `src/shop/till.py`)."], ["Till", "Sale"]), (["the price of a cart, **src/shop/till.py**"], ["Till", "Sale"]),
    (["the price of a cart at src/shop/till.py:42:7."], ["Till", "Sale"]), (["the price of a cart in ./src/shop/?"], ["Till", "Sale", "Cart"]), (["src/shop/till.py", "src/shop/cart.py"], ["Till", "Cart", "Sale"]),
    (["src"], ["Till", "Sale", "Cart", "Price"]), (["the src of it"], []), (["src/shop/gone.py"], []), (["src/shop/till.py#gone"], ["Till"])])
def test_a_path_that_the_task_names_comes_before_any_words(tmp_path, about, first):
    notes = {"Price": "# Price\n\nThe price of a cart, the price, the round price.\n", "Till": "# Till\n\nHere.\n", "Sale": "# Sale\n\nThere.\n", "Cart": "# Cart\n\nIt has wheels.\n"}
    bound = [("Till", "src/shop/till.py"), ("Sale", "src/shop/till.py#pay"), ("Cart", "src/shop/cart.py"), ("Till", "src/shop/cart.py#add"), ("Price", "src/other.py")]
    by_path = [n for n, _ in _ranked(tmp_path, about, bound, **notes)]
    if about == ["src"]:
        assert set(by_path) == set(first)
    elif first:
        assert sorted(by_path[:len(first)]) == sorted(first) and (len(first) == 4 or by_path[0] in first)
    else:
        assert by_path == []


@pytest.mark.unit
def test_two_files_of_a_task_count_for_more_than_one(tmp_path):
    notes = {"One": "# One\n\nBilling, billing, billing.\n", "Two": "# Two\n\nQuiet.\n"}
    bound = [("One", "src/a.py"), ("Two", "src/a.py"), ("Two", "src/b.py")]
    assert [n for n, _ in _ranked(tmp_path, ["billing in src/a.py and src/b.py"], bound, **notes)] == ["Two", "One"]
    assert [n for n, _ in _ranked(tmp_path, ["billing in src/a.py"], bound)] == ["One", "Two"]
    assert _ranked(tmp_path, ["src/a.py#pay"], bound) == []  # neither is bound to that
    assert _ranked(tmp_path, ["src/a.py#pay"], [*bound, ("Two", "src/a.py#pay")]) == [("Two", "")]


@pytest.mark.unit
def test_an_everyday_word_is_a_symbol_only_where_it_is_written_as_one(tmp_path):
    notes = {"Git": "# Git\n\nHow to add a file.\n", "Cart": "# Cart\n\nWheels.\n"}
    bound = [("Cart", "src/cart.py#add")]
    assert [n for n, _ in _ranked(tmp_path, ["how do I add a file"], bound, **notes)] == ["Git"]
    for said in ("how does add() work", "how does `add` work", "add", "src/old.py#add"):
        assert "Cart" in [n for n, _ in _ranked(tmp_path, [said], bound)], said
    for said in (["how do I add a file (or two)"], ["how", "do", "I", "add", "a", "file", "(or", "two)"], ["where is `it` to add a file"], ["the file in docs/add/"],
                 ["to store a file (add it to the list)"], ["add(s) a file"], ["f(...) in a file"]):
        assert [n for n, _ in _ranked(tmp_path, said, bound)] == ["Git"], said  # what stands beside a word makes it no symbol
    till = [("Cart", "src/till.py#Till"), ("Git", "src/git.py#add")]
    assert [n for n, _ in _ranked(tmp_path, ["how do I use Till to add a file"], till[:1])] == ["Cart", "Git"]
    assert [n for n, _ in _ranked(tmp_path, ["what do Till/Store share"], till)] == ["Cart"]  # that is no path
    (tmp_path / "src/Till").mkdir(parents=True)
    assert _ranked(tmp_path, ["what is in src/Till"], till) == []  # and that is one, which nothing is bound to


@pytest.mark.unit
def test_what_stands_for_no_name_finds_no_note_that_is_bound_to_a_whole_file(tmp_path):
    notes = {"Style": "# Style\n\nIts colours.\n", "Price": "# Price\n\nHow the price is put together.\n"}
    bound = [("Style", "src/style.ts"), ("Price", "src/price.py#charge_card")]
    for said in ("does charge_card(...) use the price", "does `charge_card(...)` use the price", "the price ..."):
        assert [n for n, _ in _ranked(tmp_path, [said], bound, **notes)] == ["Price"], said
    assert _ranked(tmp_path, ["..."], bound) == _ranked(tmp_path, ["`"], bound) == []


@pytest.mark.unit
def test_a_task_of_nothing_but_names(tmp_path):
    notes = {"In": "# In\n\nFirst.\n", "Out": "# Out\n\nLast.\n", "Rest": "# Rest\n\nIt waits.\n"}
    bound = [("In", "src/a.py#parse"), ("Out", "src/b.py#render"), ("Rest", "src/c.py")]
    assert [n for n, _ in _ranked(tmp_path, ["parse", "render"], bound, **notes)] == ["In", "Out"]
    for said in ("`parse`, render?", "parse render.", "src/a.py render"):
        assert [n for n, _ in _ranked(tmp_path, [said], bound)] == ["In", "Out"], said
    assert _ranked(tmp_path, ["parse", "waits"], bound) == [("Rest", "Rest")]
    for said in ("setup.py render", "`setup.py`: render", "render()  setup.py"):  # a file at the top has no slash
        assert [n for n, _ in _ranked(tmp_path, [said], [*bound, ("Rest", "setup.py")])] == ["Rest", "Out"], said
    assert _ranked(tmp_path, ["render src"], bound) == []  # one word for a folder may be a word: "run tests"
    assert _ranked(tmp_path, ["src", "assets"], bound) == []  # there is no `assets`, so both are words
    (tmp_path / "assets").mkdir()
    assert [n for n, _ in _ranked(tmp_path, ["src", "assets"], bound)] == ["In", "Out", "Rest"]  # there is, with nothing bound to it


@pytest.mark.unit
def test_folders_as_a_shell_and_a_framework_write_them(tmp_path):
    notes = {"Shop": "# Shop\n\nIt sells.\n", "Rest": "# Rest\n\nIt waits.\n", "Tests": "# How\n\nWhere tests go.\n"}
    bound = [("Shop", "app/(shop)/page.py"), ("Rest", "tests/a.py"), ("Rest", "my code/b.py")]
    assert [n for n, _ in _ranked(tmp_path, ["app/(shop)"], bound, **notes)] == ["Shop"]
    for said in ("what is in (app/(shop)/page.py)?", "what is in app/(shop)?", "it is in app/(shop)."):
        assert [n for n, _ in _ranked(tmp_path, [said], [("Rest", "app/(shop)/page.py")])] == ["Rest", "Shop"], said
    assert [n for n, _ in _ranked(tmp_path, ["app", "tests"], bound)] == ["Rest", "Shop", "Tests"]  # all of the task is folders
    assert [n for n, _ in _ranked(tmp_path, ["my code"], bound)] == ["Rest"]  # and one with a space in it
    assert [n for n, _ in _ranked(tmp_path, ["where do tests go"], bound)] == ["Tests"]
    for said in ("setup.py", "why does `setup.py` do that", "look at setup.py.", "what is in (./setup.py)?"):  # a file at the top has no slash
        assert [n for n, _ in _ranked(tmp_path, [said], [("Rest", "setup.py")])][0] == "Rest", said


@pytest.mark.unit
@pytest.mark.parametrize("said", [
    "`{}`", "(see {}).", "**{}**", "what is in ({})?", "it is in `{}`, or not", "[{}]", "(\"{}\")", "{}:", "*(`{}`)*.", "`{}/page.py`", "({}/page.py:42)", "`./{}/`", "see `{}/page.py:4:2`."])
@pytest.mark.parametrize("folder", ["app/(shop)", "app/[id]", "app/[[...id]]", "app/(a)/[b]", "(shop)/new", "app/(.)[id]"])
def test_the_brackets_of_a_folder_are_its_own_whatever_stands_around_it(tmp_path, said, folder):
    notes = {"Till": "# Till\n\nHere.\n", "Rest": "# Rest\n\nThere.\n"}  # with none of the words
    assert [n for n, _ in _ranked(tmp_path, [said.format(folder)], [("Till", f"{folder}/page.py"), ("Rest", "app/page.py")], **notes)] == ["Till"]


@pytest.mark.unit
@pytest.mark.parametrize("said", ["{}", "{}?", "(see {}).", "`{}()`.", "{}:42:7", "(`{}:42`)", "\"{}", "./{}, and more"])
def test_the_symbol_behind_a_path_is_found_whatever_stands_around_it(tmp_path, said):
    """The file is there, so with some of the marks still on it the path is one already, without the symbol."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.py").write_text("")
    for name in ("Till", "Rest"):
        _write(tmp_path, f"{name}.md", f"# {name}\n")
    b = br.Brief(tmp_path, V, [said.format("src/a.py#pay")])
    b.bind({(f"{V}/Till.md", "src/a.py#pay"): "sig", (f"{V}/Rest.md", "src/a.py#refund"): "sig"})
    assert b._bound_to_the_task() == ({"Till.md": {"src/a.py"}}, {"pay": {"Till.md"}})
    b.about = [said.format("src/a.py#gone")]
    assert b._bound_to_the_task() == ({}, {})


@pytest.mark.unit
def test_a_folder_at_the_top_that_is_all_in_brackets(tmp_path):
    for said in ("(shop)", "`(shop)`", "((shop))", "**(shop)**,"):
        assert _ranked(tmp_path, [said], [("Till", "(shop)/page.py")], Till="# Till\n\nHere.\n") == [("Till", "")], said


@pytest.mark.unit
def test_a_note_with_a_word_like_that_of_the_task_comes_after_those_with_the_word(tmp_path):
    notes = {"Store": "# Store\n\nThe cache is there.\n", "Caching": "# Caching\n\nWhat is kept.\n", "CardState": "# It\n\nOne of three.\n", "Other": "# Other\n"}
    assert [n for n, _ in _ranked(tmp_path, ["cach"], [], **notes)] == ["Caching", "Store"]
    assert [n for n, _ in _ranked(tmp_path, ["cache", "card", "state"], [])] == ["Store", "CardState"]
    _write(tmp_path, "Later.md", "---\nasbuilt: snapshot\n---\n# Later\n\nThe card, the card.\n")
    assert [n for n, _ in _ranked(tmp_path, ["card state"], [])] == ["CardState", "Later"]


@pytest.mark.unit
def test_a_dated_record_comes_after_what_is_kept_up(tmp_path):
    notes = {"Live": "# Live\n\nA relay.\n", "Then": "---\nasbuilt: snapshot\n---\n# Relay\n\nThe relay, the relay.\n"}
    assert _ranked(tmp_path, ["relay"], [], **notes) == [("Live", "Live"), ("Then", "Relay")]
    assert _ranked(tmp_path, ["relay"], [], limit=1) == [("Live", "Live")]


@pytest.mark.unit
@pytest.mark.parametrize("text, task, shown", [
    ("# Relay\n\nIt relays.\n\n## When it stops\n\nAfter a day.\n", "day", " (§ When it stops)"),
    ("# Relay\n\nIt relays.\n", "relay", ""), ("It relays.\n", "relay", ""), ("# Something else\n\nIt relays.\n", "relays", ""),
    ("# Relay\n\n## relay\n\nAfter a day.\n", "day", ""), ("---\n# mine\n---\n# My title\n\nA day.\n", "day", ""), ("Hello.\n\n## First\n\nAfter a day.\n", "day", " (§ First)"),
    ("# R\n\n## `put()` and `get()`\n\nA day.\n", "day", " (§ `put()` and `get()`)"), ("# R\n\n## The ` key\n\nA day.\n", "day", " (§ The  key)"),
    ("# R\n\n## `\n\nA day.\n", "day", ""), ("# R\n\n## `key\n\nA day.\n", "day", " (§ key)"), ("# R\n\n## ` `  `\n\nA day.\n", "day", ""),
    ("# R\n\n## `" + "long " * 30 + "`\n\nA day.\n", "day", " (§ long long")])
def test_the_line_of_a_note_says_which_section(tmp_path, text, task, shown):
    _write(tmp_path, "Relay.md", text)
    b = br.Brief(tmp_path, V, [task])
    b.reading()
    [line] = b.parts[0].lines
    assert line.startswith(f"- `{V}/Relay.md`{shown}") and ("§" in line) == bool(shown) and line.count("`") % 2 == 0 and len(line) < 220


@pytest.mark.unit
@pytest.mark.parametrize("name, heading", [("Cafe\u0301", "Café"), ("Café", "CAFE\u0301")])
def test_a_section_with_the_name_of_its_note_in_the_other_form(tmp_path, name, heading):
    """A Mac can write the name of a file with two characters for `é`."""
    note = vt.Note(f"{name}.md", f"# How it opens\n\n## {heading}\n\nAt nine.\n")
    [hit] = vt.rank_sections("nine", [note])
    assert hit.heading == heading and br.Brief(tmp_path, V)._section(hit) == ""


@pytest.mark.unit
def test_nothing_about_the_task(tmp_path):
    _write(tmp_path, "Relay.md", "# Relay\n")
    b = br.Brief(tmp_path, V, ["zebra"])
    b.reading()
    assert b.parts == [br.Part("task", "Read for: zebra", ["- No note's title, summary, headings, text or bindings match."])]


# --- the room and the time that a hook has

def _parts(**lines):
    return [br.Part("top", "", ["# Shop: brief", "", "What it is."]),
            *(br.Part(key, key.capitalize(), [f"- {key} {i} {'x' * 40}" for i in range(lines.get(key, 5))])
              for key in ("checkout", "status", "since", "session", "decisions", "trust", "read") if lines.get(key, 5))]


def _kept(text):
    """How many lines each part of a brief still has."""
    out = {}
    for l in text.split("\n"):
        if l.startswith("- "):
            key = l.split()[1]
            out[key] = out.get(key, 0) + 1
    return out


@pytest.mark.unit
def test_a_brief_gives_way_in_order_where_there_is_little_room():
    parts, end = _parts(), "Look things up."
    whole = br._text(parts, end)
    assert br._fitted(parts, end, len(whole)) == whole and br.TRIMMED not in whole
    full = dict.fromkeys(("checkout", "status", "since", "session", "decisions", "trust", "read"), 5)
    seen = []
    for room in range(len(whole) - 1, 0, -1):
        out = br._fitted(parts, end, room)
        assert len(out) <= room and (out.endswith(br.TRIMMED) or room < len(br.TRIMMED))
        if (kept := _kept(out)) not in seen:
            seen.append(kept)
    order = [("read", 4), ("read", 3), ("decisions", 4), ("decisions", 3), ("decisions", 2), ("since", 4), ("since", 3), ("since", 2), ("since", 1),
             ("session", 4), ("session", 3), ("session", 2), ("session", 1), ("status", 4), ("status", 3),
             ("read", 0), ("decisions", 0), ("since", 0), ("session", 0), ("status", 0)]
    want = []
    for key, left in order:
        full = {k: v for k, v in (full | {key: left}).items() if v}
        want.append(full)
    # One line at a time, and two where the last line of a trimmed brief needs the room of the first.
    steps = [k for k in seen if k in want]
    assert steps == [w for w in want if w in seen] and len(steps) >= len(want) - 2 and seen[:len(steps)] == steps
    assert seen[len(steps)] == {"checkout": 5, "trust": 4} and seen[-1] == {}  # then it ends where the room does
    assert parts == _parts()  # and what was handed over is as it was


@pytest.mark.unit
@pytest.mark.parametrize("line", ["x" * 30_000, "\U0001f600" * 30_000, "é" * 30_000, "x\n" * 9_000, "\U0001f600x" * 9_000], ids=["one line", "emoji", "accents", "lines", "mixed"])
@pytest.mark.parametrize("key", ["top", "checkout", "status", "read", "trust"])
def test_no_vault_makes_a_brief_longer_than_the_room(line, key):
    parts = [p._replace(lines=[*p.lines, line]) if p.key == key else p for p in _parts()]
    for only in (parts, [br.Part(key, "" if key == "top" else "One", [line])]):
        assert br._start(line, 0) == br._start(line, -1) == br._fitted(only, "Look things up.", -1) == ""
        for room in (9_500, 200, len(br.TRIMMED) + 1, len(br.TRIMMED), 10, 0):
            out = br._fitted(only, "Look things up.", room)
            assert len(out.encode("utf-16-le")) // 2 <= room and len(out) <= room and (out.endswith(br.TRIMMED) or room < len(br.TRIMMED))
            assert room != 9_500 or 1_000 < len(out) and (only is not parts or [*_kept(out)] == [*_kept(br._text(_parts()))])  # it cost no other line its place
            out.encode()  # no half of a character


def test_a_brief_of_a_large_vault_fits_the_room(shop):
    status = "".join(f"- Point {i} \U0001f600 of the status, {'which goes on ' * 40}\n" for i in range(60))
    _write(shop, "Home.md", HOME.replace("## Current status\n", f"## Current status\n\n{status}"))
    for i in range(30):
        _write(shop, f"Note {i} {'with a long name ' * 8}.md", f"---\nsummary: {'It says a lot. ' * 40}\n---\n# Note {i}\n\n`foo()` and `bar()`.\n")
    _commit(shop)
    _sub(shop, "src/pkg/a.py", "return x", "return x + 1")
    whole = br.brief(shop, V)
    out = br.brief(shop, V, max_chars=3_000)
    assert len(whole) > 6_000 and br.TRIMMED not in whole and len(out) <= 3_000 and out.endswith(br.TRIMMED)
    assert _part(out, "This checkout") == _part(whole, "This checkout") and "CHANGED" in _part(out, "Which notes to trust")


@pytest.fixture
def hangs(tmp_path, monkeypatch):
    """A drift that says nothing for 25 seconds; the process that is it, whatever the test does, is ended after the test."""
    drift, pids = tmp_path / "bin/drift", tmp_path / "pids"
    drift.parent.mkdir()
    drift.write_text(f"#!/bin/sh\necho $$ >> '{pids}'\nexec sleep 25\n")  # `exec`: the sleep keeps that id
    drift.chmod(0o755)
    monkeypatch.setenv("ASBUILT_DRIFT", str(drift))
    start = time.monotonic()
    yield pids
    for pid in pids.read_text().split() if pids.exists() and time.monotonic() - start < 25 else ():  # later its id may be another's
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(pid), signal.SIGTERM)


def test_a_check_that_takes_too_long_costs_the_check_and_not_the_brief(shop, hangs):
    whole = "Which notes to trust"
    start = time.monotonic()
    out = br.brief(shop, V, audit_timeout=1.5)
    assert time.monotonic() - start < 15 and hangs.exists()
    assert _part(out, whole).strip().split("\n")[1:] == [
        "- Not checked: drift check timed out (>1.5s); run asbuilt verify. Treat what notes say about code as unverified."]
    for title in ("This checkout", "Status, from", "Newest session log", "Newest decisions"):
        assert _part(out, title)
    assert "of its files changed in the last 15 commits" in _part(out, "Read next")  # drift.lock was read before that, so the bindings are known
    [pid] = hangs.read_text().split()
    with pytest.raises(ProcessLookupError):  # and drift isn't left behind: nobody else would stop it
        os.kill(int(pid), 0)


def test_what_a_sparse_checkout_leaves_out_is_copied_within_the_time(shop, tmp_path, monkeypatch):
    _git(shop, "sparse-checkout", "set", "docs")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    assert "3 notes checked" in br.brief(shop, V, audit_timeout=60)
    out = br.brief(shop, V, audit_timeout=1e-6)  # git is stopped before it has begun
    assert "- Not checked: this sparse checkout took too long to complete (>5e-07s); run asbuilt verify. Treat" in out and _part(out, "Status, from") and _part(out, "Read next")
    (shop / "drift.lock").write_text("<<<<<<< ours\n")
    assert "took too long" in br.brief(shop, V, audit_timeout=1e-6)
    assert not [*(tmp_path / "tmp").iterdir()]


def test_untracked_files_are_copied_within_the_time_too(shop, tmp_path, monkeypatch):
    _git(shop, "sparse-checkout", "set", "docs")
    for i in range(100):
        _write(shop, f"data/{i}.txt", "x")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    copy = shutil.copy
    monkeypatch.setattr(shutil, "copy", lambda *a: (time.sleep(0.2), copy(*a))[1])  # 20 s for all of them
    start = time.monotonic()
    assert "this sparse checkout took too long to complete (>1.5s)" in br.brief(shop, V, audit_timeout=3)
    assert time.monotonic() - start < 12 and not [*(tmp_path / "tmp").iterdir()]


@pytest.mark.parametrize("command", ["ls-files -z --others", "diff -z --name-only"])
def test_git_has_no_longer_to_look_for_them_than_there_is(shop, tmp_path, monkeypatch, command):
    """A folder with a million files of data takes git longer to read than the hook has."""
    _git(shop, "sparse-checkout", "set", "docs")
    git, slow = shutil.which("git"), tmp_path / "bin/git"
    for made in ("bin", "tmp"):
        (tmp_path / made).mkdir()
    slow.write_text(f"#!/bin/sh\ncase \"$*\" in *'{command}'*) echo x >> '{tmp_path}/asked'; exec sleep 20;; esac\nexec '{git}' \"$@\"\n")
    slow.chmod(0o755)
    monkeypatch.setenv("PATH", f"{slow.parent}:{os.environ['PATH']}")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired), staged.complete(shop, V, 3):
        pass
    assert time.monotonic() - start < 15 and not [*(tmp_path / "tmp").iterdir()] and (tmp_path / "asked").exists()


def test_a_sparse_checkout_that_git_takes_too_long_over_without_a_limit(shop, monkeypatch):
    """git has a minute of its own for each command, also where nobody said how long the check may take."""
    def slow(*_a, **_kw):
        raise subprocess.TimeoutExpired("git", 59.98)  # Python 3.12 gives what was left of it
    _git(shop, "sparse-checkout", "set", "docs")
    monkeypatch.setattr(staged, "tree", slow)
    out = br.brief(shop, V)
    assert "- Not checked: this sparse checkout took too long to complete (>60s); run asbuilt verify. Treat" in out and _part(out, "Read next")


@pytest.mark.parametrize("given, copying", [(11.0, 4.0), (8.0, 4.0), (3.0, 1.5), (None, None)])
def test_the_copy_of_a_sparse_checkout_has_half_of_the_time_and_four_seconds_at_most(shop, monkeypatch, given, copying):
    """The rest is for the check, and to remove the copy."""
    asked = []

    @contextlib.contextmanager
    def complete(repo, vault_rel, timeout=None):
        asked.append(timeout)
        yield repo
    monkeypatch.setattr(staged, "complete", complete)
    br.brief(shop, V, audit_timeout=given)
    assert asked[0] == copying


@pytest.fixture
def link_hangs(hangs, tmp_path, monkeypatch):
    """A drift that checks, and hangs when it is asked for a fingerprint."""
    slow = tmp_path / "bin/slow"
    slow.write_text(f"#!/bin/sh\n[ \"$1\" = link ] && exec '{os.environ['ASBUILT_DRIFT']}'\nexec '{shutil.which('drift')}' \"$@\"\n")
    slow.chmod(0o755)
    monkeypatch.setenv("ASBUILT_DRIFT", str(slow))
    return hangs


def test_drift_is_stopped_whatever_it_was_asked(shop, link_hangs):
    """For a note whose code has changed it is asked for fingerprints too, after its check."""
    _sub(shop, "src/pkg/a.py", "return x", "return x + 1")
    assert "Not checked: drift check timed out (>5s)" in br.brief(shop, V, audit_timeout=5)
    assert (pids := link_hangs.read_text().split())
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid), 0)


def test_a_check_that_is_out_of_time_does_nothing_more(shop, link_hangs, monkeypatch):
    """It would go on beside the rest of the brief, with a folder for each fingerprint that drift has no time for."""
    for i in range(12):
        _write(shop, f"N{i:02}.md", f"# N{i:02}\n\n`foo()` is one.\n")
    with monkeypatch.context() as well:
        well.delenv("ASBUILT_DRIFT")
        _commit(shop)
    _sub(shop, "src/pkg/a.py", "return x", "return x + 1")
    made, looked, threads = [], [], {*threading.enumerate()}
    folder, look = tempfile.TemporaryDirectory, gitx.blob_bytes
    monkeypatch.setattr(tempfile, "TemporaryDirectory", lambda *a, **kw: (made.append(kw.get("prefix")), folder(*a, **kw))[1])
    monkeypatch.setattr(gitx, "blob_bytes", lambda *a, **kw: (looked.append(a), look(*a, **kw))[1])
    assert "Not checked: drift check timed out (>5s)" in br.brief(shop, V, audit_timeout=5)
    assert made == ["asbuilt-fingerprint-"] and len(looked) == 1 and len(link_hangs.read_text().split()) == 1
    assert not [t for t in threading.enumerate() if t not in threads]


@pytest.mark.unit
def test_there_is_no_fingerprint_without_any_time(tmp_path, monkeypatch):
    monkeypatch.setenv("ASBUILT_DRIFT", sys.executable)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", lambda *_a, **_kw: pytest.fail("made a folder"))
    assert not drift_io.expired()
    for left, over in ((None, False), (60, False), (0, True), (-1, True)):
        with drift_io.until(left if left is None else time.monotonic() + left):
            assert drift_io.expired() == over
            if over:
                assert drift_io.fingerprint("a.py#f", b"def f(): pass\n", tmp_path) is None
    assert not drift_io.expired()


def test_notes_that_there_was_no_time_for_are_not_taken_for_checked(shop, monkeypatch):
    records = RecordStore.at(shop, V)
    assert (done := au.audit_vault(records)).failed is None and len(done.reports) > 3
    ask, checked = drift_io.check_json, []
    monkeypatch.setattr(drift_io, "check_json", lambda *a, **kw: (ask(*a, **kw), drift_io._until.set(time.monotonic()))[0])  # the time ends with it
    monkeypatch.setattr(ck, "check", lambda *a, **_kw: checked.append(a))
    with drift_io.until(time.monotonic() + 60):
        late = au.audit_vault(records, include_unchecked=True, include_ack_counts=True)
    assert late.failed and "no time left" in late.failed and not checked and [r.note for r in late.reports] == [r.note for r in done.reports]
    assert {r.state for r in late.reports} == {ck.UNKNOWN}


@pytest.mark.unit
def test_drift_has_its_usual_time_or_what_is_left_if_that_is_less(tmp_path, monkeypatch):
    given = []
    monkeypatch.setenv("ASBUILT_DRIFT", sys.executable)
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: (given.append(kw["timeout"]), subprocess.CompletedProcess(args, 0, "{}", ""))[1])
    drift_io.check_json(tmp_path)
    for left in (None, 3600, 5):
        with drift_io.until(left and time.monotonic() + left):
            drift_io.check_json(tmp_path)
    assert given[:3] == [drift_io.CHECK_TIMEOUT] * 3 and 0 < given[3] <= 5
    with drift_io.until(time.monotonic()), pytest.raises(drift_io.DriftStopped, match="no time left"):
        drift_io.check_json(tmp_path)
    drift_io.check_json(tmp_path)
    assert given[4:] == [drift_io.CHECK_TIMEOUT]  # it wasn't started without any time, and afterwards it has its own again


def test_the_time_for_the_check_runs_from_its_start(shop, hangs, monkeypatch):
    status = br.Brief.status
    monkeypatch.setattr(br.Brief, "status", lambda self: (time.sleep(1.5), status(self))[1])
    waited = []
    trust = br.Brief.trust
    monkeypatch.setattr(br.Brief, "trust", lambda self, said: (waited.append(time.monotonic()), trust(self, said))[1])
    decisions = br.Brief.decisions
    monkeypatch.setattr(br.Brief, "decisions", lambda self: (decisions(self), waited.append(time.monotonic()))[0])
    assert "timed out (>1s)" in br.brief(shop, V, audit_timeout=1.0)
    assert waited[1] - waited[0] < 0.5  # it had passed while git and the notes were read


def test_a_check_within_its_time_says_what_it_finds(shop, monkeypatch):
    assert "3 notes checked" in _part(br.brief(shop, V, audit_timeout=60), "Which notes to trust")

    def late(*_a, **_kw):
        raise TimeoutError("a timeout of its own")
    monkeypatch.setattr(au, "audit_vault", late)
    with pytest.raises(TimeoutError, match="of its own"):  # and it isn't taken for the brief's
        br.brief(shop, V, audit_timeout=60)


# --- the hook for a new session

def _session(folder, monkeypatch, capsys, **given):
    monkeypatch.setattr(session_start, "read_input", lambda: {"cwd": str(folder), **given})
    assert session_start.main() == 0
    out = capsys.readouterr()
    assert out.err == ""
    if not out.out:
        return None
    said = json.loads(out.out)["hookSpecificOutput"]
    assert said["hookEventName"] == "SessionStart" and out.out.isascii()
    return said["additionalContext"]


@pytest.mark.parametrize("given", [{"source": "startup"}, {"source": "clear"}, {}])
def test_a_session_that_starts_with_nothing_gets_the_brief(shop, monkeypatch, capsys, given):
    told = _session(shop / "src", monkeypatch, capsys, **given)
    assert told == br.brief(shop, V) and "Which notes to trust" in told


@pytest.mark.unit
@pytest.mark.parametrize("source", ["resume", "fork", "compact", "something new"])
def test_a_session_that_has_its_context_gets_nothing(tmp_path, monkeypatch, capsys, source):
    assert _session(tmp_path, monkeypatch, capsys, source=source) is None


def test_a_session_where_there_is_nothing_to_brief(shop, tmp_path, monkeypatch, capsys):
    (tmp_path / "plain").mkdir()
    assert _session(tmp_path / "plain", monkeypatch, capsys, source="startup") is None  # no repository
    subprocess.run(["git", "init", "-q", str(tmp_path / "other")], check=True)
    assert _session(tmp_path / "other", monkeypatch, capsys, source="startup") is None  # no vault
    with monkeypatch.context() as theirs:  # git refuses a folder of somebody else's, and that isn't the same as no repository
        theirs.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
        theirs.setenv("GIT_CONFIG_SYSTEM", os.devnull)  # GitHub's machines trust every folder there
        theirs.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        assert "failed to run (GitError: " in (told := _session(shop / "src", monkeypatch, capsys, source="startup")) and "dubious" in told
    (shop / ".asbuilt/config.json").write_text("{")
    assert "freshness check failed to run (ConfigError: " in _session(shop, monkeypatch, capsys, source="startup")


def test_a_session_does_not_wait_for_a_drift_that_hangs(shop, hangs):
    """In a process of its own: what the deadline of a hook ends would be the test run, and with 0."""
    code = "from asbuilt.hooks import session_start as s; s.AUDIT_TIMEOUT_S, s.MAX_CHARS = 1.0, 1_000; raise SystemExit(s.main())"
    p = subprocess.run([sys.executable, "-c", code], input=json.dumps({"cwd": str(shop), "source": "startup"}), capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and p.stderr == "" and hangs.exists()
    told = json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]
    assert len(told) <= 1_000 and told.endswith(br.TRIMMED)
    assert "drift check timed out (>1s); run asbuilt verify" in told and "On `main`" in told


@pytest.mark.unit
def test_the_hook_asks_for_what_fits():
    assert session_start.MAX_CHARS == 9_500 < 10_000 and session_start.AUDIT_TIMEOUT_S == 11
    [group] = install.claude_hooks({"session-start"})["SessionStart"]
    assert hooks.DEADLINE_S == 15 < session_start.DEADLINE_S == 20 < group["hooks"][0]["timeout"]


@pytest.mark.unit
def test_the_hook_for_a_new_session_has_a_later_deadline(tmp_path, monkeypatch):
    left = []
    monkeypatch.setattr(session_start, "read_input", lambda: (left.append(signal.getitimer(signal.ITIMER_REAL)[0]), {"source": "resume"})[1])
    assert session_start.main() == 0 and 15 < left[0] <= 20 and signal.getitimer(signal.ITIMER_REAL)[0] == 0


def test_what_to_read_next(repo):
    _write(repo, "Home.md", _home("- Carts work.") + "\n## Reading order\n\n| Note |\n|---|\n| [[Rules\\|the rules]] |\n| [[Sessions]] |\n| [[Design]] |\n")
    _write(repo, "Rules.md", "# Rules\n\nBe kind.\n")
    _write(repo, "Sessions/Sessions.md", "# Sessions\n\nThe logs.\n")
    _write(repo, "Design/Design.md", "# Design\n\n" + "A folder note that says it all. " * 20)
    (repo / "README.md").write_text("# Shop\n\n```sh\n# run it\n```\n\n## A run\n\n## Build and test\n\n    make\n")
    (repo / "CLAUDE.md").symlink_to("README.md")
    read = _part(br.brief(repo, V), "Read next").strip().split("\n")[1:]
    assert read[0] == "- To build, run or test: `README.md` line 9 (Build and test)"
    assert [l.split("`")[1] for l in read[1:3]] == [f"{V}/Rules.md", f"{V}/Design/Design.md"] and "Sessions" not in "".join(read)


# --- claims that expire

def test_a_claim_that_something_is_not_there_expires_when_it_arrives(repo, capsys):
    _write(repo, "N.md", "# N\n\nNo export yet, until `run_export()`.\n\nIt will use `foo()`.\n")
    _commit(repo)
    (repo / "src/pkg/new.py").write_text("def run_export():\n    return 1\n")
    capsys.readouterr()
    _commit(repo, blocked=True)
    out = capsys.readouterr().out
    assert "src/pkg/new.py#run_export: exists now, and the note says something isn't there until `run_export()` does. Note lines mentioning it: 3." in out
    _git(repo, "commit", "-qm", "skipped the gate")
    assert _verify() == 1
    _sub(repo, f"{V}/N.md", "No export yet, until", "Export is")
    _commit(repo)
    assert _verify() == 0 and "src/pkg/new.py#run_export" in st.load(repo / V).latest("N.md").bindings


def test_a_note_with_nothing_but_such_a_claim_is_asked_too(repo):
    _write(repo, "N.md", "# N\n\nNot built until `run_export()`.\n")
    _commit(repo)
    assert _state(repo, "N.md").reasons == ["unbound"]
    (repo / "src/pkg/new.py").write_text("def run_export():\n    return 1\n")
    _commit(repo, blocked=True)
    assert cli.main(["ack", "N.md", "-m", "meant the command"]) == 0
    _commit(repo)


def test_until_a_name_that_was_there_already_claims_nothing(repo):
    _write(repo, "N.md", "# N\n\nIt waits until `foo()` returns.\n")
    _commit(repo)
    assert _state(repo, "N.md").state == ck.FRESH and _verify() == 0


# --- the scaffold and the instructions

def test_a_new_vault_has_what_projects_kept_adding(tmp_path):
    r = tmp_path / "new"
    r.mkdir()
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    scaffold.new_vault(r, "docs/vault")
    home = (r / "docs/vault/Home.md").read_text()
    for part in ("## Current status", "*As of 20", "## Reading order for a fresh agent", "## Working here", "[[Decision Log]]"):
        assert part in home
    assert (r / "CLAUDE.md").read_text() == "@AGENTS.md\n" and "asbuilt brief" in (r / "AGENTS.md").read_text()
    log = (r / "docs/vault/Decision Log.md").read_text()
    assert "## Accepted (user)" in log and "## Agent decisions" in log
    assert "Status, from docs/vault/Home.md" in br.brief(r, "docs/vault")  # before the first commit, too


def test_a_new_vault_leaves_an_existing_claude_md_alone(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "CLAUDE.md").write_text("# Mine\n")
    scaffold.new_vault(tmp_path, "docs/vault")
    assert (tmp_path / "CLAUDE.md").read_text().startswith("# Mine\n\n<!-- >>> asbuilt >>> -->\n## Live documentation (asbuilt)\n") and not (tmp_path / "AGENTS.md").exists()


def test_a_new_vault_keeps_the_front_page_that_is_there(tmp_path):
    """An empty Home.md next to it is what `brief` would read instead."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "docs/vault").mkdir(parents=True)
    (tmp_path / "docs/vault/Start Here.md").write_text("# Shop\n\n## Current status\n\nSelling.\n")
    log = scaffold.new_vault(tmp_path, "docs/vault")
    assert not (tmp_path / "docs/vault/Home.md").exists() and any("Start Here.md" in l and l.startswith("keep") for l in log)
    assert "`docs/vault/Start Here.md`" in (tmp_path / "AGENTS.md").read_text() and "Selling." in br.brief(tmp_path, "docs/vault")


def _made(folder, memory=None):
    """The files of a new vault, by their path; config.json without `memory`."""
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    if memory is not None:
        (folder / ".asbuilt").mkdir(exist_ok=True)
        (folder / ".asbuilt/config.json").write_text(json.dumps({"vault": "", "memory": memory}))  # no vault: `new-vault` puts that right
    scaffold.new_vault(folder, "vault", name="V")
    assert scaffold.new_vault(folder, "vault", name="V") == []  # the second run finds all of it
    files = {p.relative_to(folder).as_posix(): p.read_text() for p in folder.rglob("*") if p.is_file() and ".git" not in p.relative_to(folder).parts}
    said = json.loads(files.pop(".asbuilt/config.json"))
    assert said.pop("memory", None) == memory
    return files | {"config": said}


def test_a_new_vault_in_the_places_that_the_settings_name(tmp_path):
    usual = _made(tmp_path / "one/r")
    assert {f.removeprefix("vault/") for f in usual if f.startswith("vault/") and "/." not in f} == {
        "Home.md", "Decision Log.md", "Modules/Modules.md", "Concepts/Concepts.md", "Reference/Reference.md", "Sessions/Sessions.md",
        "Templates/Module note.md", "Templates/Session log.md", "Templates/Concept.md"}
    assert "- [[Decision Log]] · [[Modules]] · [[Concepts]] · [[Reference]] · [[Sessions]]" in usual["vault/Home.md"]
    assert json.loads(usual["vault/.obsidian/templates.json"]) == {"folder": "Templates"}
    assert usual["config"] == {"vault": "vault", "snapshot_globs": ["Reference/Review *", "Sessions/*", "Templates/*"]}
    written_out = {"home": "Home.md", "decision_log": "Decision Log.md", "sessions_dir": "Sessions/", "templates_dir": "./Templates"}
    assert _made(tmp_path / "two/r", written_out) == usual  # to write the usual names out changes nothing


def test_a_new_vault_with_names_of_its_own(tmp_path):
    memory = {**OWN, "sessions_dir": "docs/journal [old]/", "templates_dir": "docs/forms?"}
    made = _made(tmp_path / "a", memory)
    assert {f.removeprefix("vault/") for f in made if f.startswith("vault/") and "/." not in f} == {
        "docs/Front page.md", "docs/adr/Log.md", "Modules/Modules.md", "Concepts/Concepts.md", "Reference/Reference.md",
        "docs/journal [old]/journal [old].md", "docs/forms?/Module note.md", "docs/forms?/Session log.md", "docs/forms?/Concept.md"}
    home = made["vault/docs/Front page.md"]
    assert "[[Log]]" in home and "`docs/journal [old]/`" in home and "`docs/forms?/`" in home
    assert not any(usual in home for usual in ("Decision Log", "Sessions", "`Templates/`", "{"))
    assert json.loads(made["vault/.obsidian/templates.json"]) == {"folder": "docs/forms?"}
    assert made["config"]["snapshot_globs"] == ["Reference/Review *", "docs/forms[?]/*", "docs/journal [[]old]/*"]
    r = tmp_path / "a"
    assert config.is_snapshot(r, "docs/journal [old]/1 Start.md") and not config.is_snapshot(r, "docs/journal o/1.md")
    assert made["vault/docs/adr/Log.md"].startswith("# Log\n")
    assert "(see `vault/docs/Front page.md` for" in made["AGENTS.md"] and "go in `docs/journal [old]/` and" in made["AGENTS.md"]
    out = br.brief(r, "vault")
    assert "Status, from vault/docs/Front page.md" in out and "no note there" not in out  # no log yet, but the note about the logs


@pytest.mark.parametrize("text", ["", "{}"])
def test_a_new_vault_where_config_json_says_nothing(tmp_path, text):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".asbuilt").mkdir()
    (tmp_path / ".asbuilt/config.json").write_text(text)
    scaffold.new_vault(tmp_path, "vault")
    assert (tmp_path / "vault/Home.md").is_file() and config.load(tmp_path).vault == "vault"
    (tmp_path / ".asbuilt/config.json").write_text("{")
    with pytest.raises(config.ConfigError, match=r"^\.asbuilt/config\.json is not valid JSON"):
        scaffold.new_vault(tmp_path, "other")


def test_a_place_that_the_vault_has_in_other_letters_is_refused(tmp_path):
    """`sessions/*` matches nothing in `Sessions/`, so the logs there would be checked, and stop commits."""
    (tmp_path / "vault/Sessions").mkdir(parents=True)
    if not (tmp_path / "vault/sessions").exists():
        pytest.skip("this file system tells `sessions` from `Sessions`")
    for said in ("sessions", "sessions/2026"):
        with pytest.raises(SetupError, match=f"\"memory.sessions_dir\" in config.json is '{said}', and the vault has 'Sessions', not 'sessions'"):
            _made(tmp_path, {"sessions_dir": said})
        assert [p.name for p in (tmp_path / "vault").iterdir()] == ["Sessions"]


def test_a_new_vault_keeps_the_front_page_that_the_settings_name(tmp_path):
    (tmp_path / "vault").mkdir()
    (tmp_path / "vault/Start Here.md").write_text("# Mine\n")
    (tmp_path / "vault/Page.md").write_text("# Page\n")
    made = _made(tmp_path, {"home": "Page.md"})
    assert made["vault/Page.md"] == "# Page\n" and "vault/Home.md" not in made and "`vault/Page.md`" in made["AGENTS.md"]


NO_PLACE = [({key: said}, key, why) for key in ("home", "decision_log") for said, why in {
    "Page": "needs a name that ends in .md", ".md": "needs a name that ends in .md", "docs/.md/": "needs a name that ends in .md",
    ".trash/Page.md": "holds no notes", ".Trash/Page.md": "holds no notes", "docs/.obsidian/Page.md": "holds no notes",
    "Sessions/Page.md": "would be a dated record", "Reference/Review of it.md": "would be a dated record", "Templates/Page.md": "would be a template",
    "docs/Templates/Page.md": "would be a template", "Modules/Modules.md": "for something else", "Concepts/Concepts.md/Page.md": "for something else",
    "Templates": "needs a name", "sessions/Page.md": "'sessions' and 'Sessions' are the same to a Mac", "modules/Page.md": "are the same to a Mac",
    "reference/Reference.md": "are the same to a Mac"}.items()] + [
    ({"home": "Decision Log.md"}, "home", "for something else"), ({"home": "decision log.md"}, "home", "are the same to a Mac"),
    ({"decision_log": "Home.md"}, "decision_log", "for something else"),
    ({"home": "Page.md", "decision_log": "./Page.md"}, "decision_log", "for something else"),
    ({"home": "docs/Page.md", "decision_log": "docs/page.md"}, "decision_log", "are the same to a Mac"),
    ({"home": "docs/Front.md", "decision_log": "Docs/Log.md"}, "decision_log", "'Docs' and 'docs' are the same to a Mac"),
    ({"home": "docs.md", "decision_log": "docs.md/Log.md"}, "decision_log", "needs 'docs.md' for something else"),
    ({"home": "Log.md", "sessions_dir": "Log.md"}, "home", "needs 'Log.md' for something else"),
    ({"home": "Log/Page.md", "sessions_dir": "Log"}, "home", "would be a dated record"), ({"home": "forms/Page.md", "templates_dir": "forms"}, "home", "would be a template"),
    ({"sessions_dir": "reference"}, "sessions_dir", "'reference' and 'Reference' are the same to a Mac"), ({"sessions_dir": "Modules/"}, "sessions_dir", "for something else"),
    ({"sessions_dir": ".trash"}, "sessions_dir", "holds no notes"), ({"sessions_dir": "Templates/logs"}, "sessions_dir", "would be a template"),
    ({"sessions_dir": "Log", "templates_dir": "Log"}, "sessions_dir", "would be a template"), ({"sessions_dir": "home.md"}, "sessions_dir", "are the same to a Mac"),
    ({"templates_dir": "Concepts"}, "templates_dir", "'Concepts/Concepts.md' would be a template"), ({"templates_dir": "Sessions"}, "templates_dir", "would be a template"),
    ({"templates_dir": ".obsidian/templates"}, "templates_dir", "holds no notes"), ({"templates_dir": "concepts"}, "templates_dir", "are the same to a Mac")]


@pytest.mark.parametrize("front, memory, taken_for", [
    ("Index.md", {"decision_log": "Home.md"}, "the home note"), (None, {"home": "DECISION.md"}, "the decision log")])
def test_a_place_with_the_usual_name_of_another_is_refused(tmp_path, front, memory, taken_for):
    (tmp_path / "vault").mkdir()
    if front:
        (tmp_path / "vault" / front).write_text("# Mine\n")
    with pytest.raises(SetupError, match=f"and that would be taken for {taken_for}. Nothing was changed"):
        _made(tmp_path, memory)
    assert [p.name for p in (tmp_path / "vault").iterdir()] == ([front] if front else [])


def test_places_that_do_not_fit_together_are_refused(tmp_path):
    """On every system, because a Mac may check it out. Nothing is written, not even the part that would be right."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".asbuilt").mkdir()
    settings = tmp_path / ".asbuilt/config.json"
    for memory, key, why in NO_PLACE:
        settings.write_text(text := json.dumps({"vault": "vault", "memory": memory}))
        for dry in (True, False):
            with pytest.raises(SetupError) as e:
                scaffold.new_vault(tmp_path, "vault", dry=dry)
            said = str(e.value)
            assert said.startswith(f'"memory.{key}" in config.json is {memory[key]!r}, and ') and why in said and said.endswith(". Nothing was changed."), (memory, said)
        assert sorted(p.name for p in tmp_path.iterdir()) == [".asbuilt", ".git"] and settings.read_text() == text


@pytest.mark.parametrize("memory", [
    {"home": "Home.md/", "decision_log": "./docs//Log.md/"}, {"home": "Modules/Page.md", "decision_log": "Reference/Log.md"},
    {"sessions_dir": "Modules/Log", "templates_dir": "Modules/Log/forms"}, {"home": "Templates/Page.md", "templates_dir": "forms"},
    {"home": "Sessions/Page.md", "decision_log": "Sessions/Log.md", "sessions_dir": "log"}, {"home": "Decisions.md"}])
def test_a_brief_finds_what_a_new_vault_has_made(tmp_path, memory):
    """And the commit checks the home note and the decision log."""
    made = _made(tmp_path, memory)
    there = vt.Vault.load(tmp_path / "vault", config.load(tmp_path).memory)
    assert not there.missing and there.session_logs == []
    assert (there.home.rel, there.decision_log.rel) == (vt.path(memory.get("home", "Home.md")), vt.path(memory.get("decision_log", "Decision Log.md")))
    assert not any(config.is_snapshot(tmp_path, n.rel, n.text) for n in (there.home, there.decision_log)) and f"vault/{there.home.rel}" in made
