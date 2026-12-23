"""Step 4: the briefing (P47), the scaffold (P48) and claims that expire (P49)."""

import os
import shutil
import subprocess

import pytest

from asbuilt import brief as br, check as ck, cli, install, scaffold, stamp as stp, stamps as st
from asbuilt.hooks import pre_commit
from test_records import V, _ack, _commit, _git, _state, _sub, _verify, repo  # noqa: F401  (a fixture)

pytestmark = pytest.mark.skipif(shutil.which("drift") is None, reason="drift is not installed")


def _write(r, rel, text):
    p = r / V / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _part(out, title):
    """The lines under the heading that starts with `title`, the heading included."""
    out = "\n" + out
    assert f"\n## {title}" in out, out
    return f"## {title}" + out.split(f"\n## {title}", 1)[1].split("\n## ", 1)[0]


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


@pytest.fixture
def shop(repo):
    _write(repo, "Home.md", HOME)
    _write(repo, "Decision Log.md", LOG)
    _write(repo, "Design/Carts.md", "---\nsummary: How a cart is kept.\n---\n# Carts\n\n`foo()` keeps it.\n")
    _write(repo, "Sessions/2026-12-01 Carts.md", "---\nasbuilt: snapshot\n---\n# Carts\n\nBuilt the carts. More text.\n\n## Next\n\n- Payments.\n- Tests.\n")
    _write(repo, "Sessions/2026-11-20 Start.md", "---\nasbuilt: snapshot\n---\n# Start\n\nStarted.\n")
    _commit(repo)
    return repo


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
    for i in range(br.MANY_ACKS):
        assert "since anyone edited them" not in br.brief(shop, V)
        _sub(shop, "src/pkg/a.py", "return x", "return x + 1")
        _ack(shop, "A.md")
        _ack(shop, "Design/Carts.md")
        _sub(shop, "src/pkg/a.py", "# c1", "# c1!")  # and one the gate acks by itself, which doesn't count
        _commit(shop)
    assert "general claims with care: Design/Carts.md (5), A.md (5)" in _part(br.brief(shop, V), "Which notes to trust")
    stp.compact(shop, V)
    assert st.load(shop / V).latest("A.md").acks == 5
    _write(shop, "A.md", "# A\n\nNow uses `foo()` well.\n")
    _commit(shop)
    assert st.load(shop / V).latest("A.md").acks == 0


def test_acks_recorded_before_the_count_was_kept(shop):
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


@pytest.mark.parametrize("about, first", [(["src/pkg/a.py"], "vault/A.md"), (["how", "carts", "work"], "Design/Carts.md"), (["bar()"], "vault/B.md")])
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
    s = br.find(text, br.STATUS)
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


def test_an_entry_is_as_old_as_its_newest_line(repo):
    _write(repo, "Home.md", _home(*(f"- Entry {i} " + "goes on " * 50 + "\n  to its end." for i in range(6))))
    _commit_on(repo, "2026-01-01")
    _sub(repo, f"{V}/Home.md", "Entry 0", "Entry 0, new,")
    for i in range(1, 5):
        _sub(repo, f"{V}/Home.md", f"Entry {i} ", f"Entry {i}. ")
    _commit_on(repo, "2026-01-02")
    text = (repo / V / "Home.md").read_text()
    _write(repo, "Home.md", text[:text.rindex("to its end")] + "to its new end.\n")
    _commit_on(repo, "2026-01-03")
    status = _part(br.brief(repo, V), "Status")
    assert "Entry 5" in status and "Entry 4" not in status and "- (2 more in the note)" in status


def test_a_status_entry_is_cut_only_if_the_space_is_needed(repo):
    long = "- Carts " + "work well " * 100 + "to the end."
    _write(repo, "Home.md", _home(long))
    _commit(repo)
    assert "to the end." in _part(br.brief(repo, V), "Status")
    _write(repo, "Home.md", _home("- **Next:** payments.", "- Release 1", "  - **Next**: refunds."))
    _commit_on(repo, "2026-01-01")
    _write(repo, "Home.md", _home("- **Next:** payments.", "- Release 1", "  - **Next**: refunds.", *[long] * 5))
    _commit_on(repo, "2026-01-02")
    status = _part(br.brief(repo, V), "Status")
    assert "**Next:** payments." in status and "**Next**: refunds." in status and "more in the note" in status  # older than the rest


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
    _write(r, "Decision Log.md", "# Decision Log\n\n" + text)
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "x")
    return _part(br.brief(r, V), "Newest decisions").strip().split("\n")[1:]


@pytest.mark.parametrize("log", [
    "- 2026-01-01: D1\n- 2026-02-01: D2\n- 2026-02-01: D3\n- 2026-03-01: D4\n",
    "- 2026-03-01: D4\n- 2026-02-01: D3\n- 2026-02-01: D2\n- 2026-01-01: D1\n",
    "| Date | What |\n|---|---|\n| 2026-02-01 | D2 |\n| 2026-02-01 | D3 |\n| 2026-03-01 | D4 |\n\nWords.\n",
    "## 2026-03-01 — D4\n\n- why\n\n## 2026-02-01: D3\n\n## 2026-02-01 D2\n",
    "## 2026-02-01\n\nD2\n\n- D3\n\n## 2026-03-01\n\nD4\n\n## About\n\n- how to add one\n"])
def test_the_newest_decisions_by_their_own_dates(repo, log):
    assert _decisions(repo, log) == ["- 2026-03-01: D4", "- 2026-02-01: D3", "- 2026-02-01: D2"]


@pytest.mark.parametrize("row, shown", [
    ("- **2026-03-01 — Use X.** It is quick.", "**Use X.** It is quick."), ("- **D4** (2026-03-01): use X", "D4: use X"),
    ("| D4 | 2026-03-01 | use X |", "D4: use X"), ("| D4 | use X | 2026-03-01 |", "D4 — use X"),
    ("### D4: use X (2026-03-01)", "D4: use X"), ("- 2026-03-01: use X until 2027-01-01", "use X until 2027-01-01")])
def test_a_decision_is_shown_with_its_date_once(repo, row, shown):
    assert _decisions(repo, row + "\n") == [f"- 2026-03-01: {shown}"]


def test_a_decision_without_a_date_has_that_of_its_commit(repo):
    _decisions(repo, "- D1\n- D2\n")
    assert len(_decisions(repo, "- D1\n- D2\n- D3\n- D4\n- D5\n")) == 3
    _write(repo, "Home.md", _home("- Carts work."))
    _commit_on(repo, "2026-01-01")
    assert len(_decisions(repo, "- D1\n- D2\n- D3\n- D4\n- D5\n- D6\n- D7\n")) == 6  # all newer than the status


def test_the_latest_open_question_and_what_was_decided(repo):
    log = "## Open\n\n- 2026-03-01: newest question\n- 2026-01-01: oldest question\n\n## 2026-02-01 — Open source it\n"
    assert _decisions(repo, log) == ["- 2026-02-01: Open source it", "- Open: 2. Latest: 2026-03-01 — newest question"]


def test_a_dated_section_of_a_table_is_no_decision(repo):
    log = ("## Accepted\n\n| ID | Date | Decision |\n|---|---|---|\n| D1 | 2026-03-01 | Use postgres |\n| D2 | 2026-03-02 | No accounts |\n\n"
           "## Proposed (awaiting review)\n\n| ID | Date | Plan |\n|---|---|---|\n| P1 | 2026-01-01 | A plan |\n\n"
           "## Also proposed\n\n| ID | Date | Plan |\n|---|---|---|\n| P2 | 2026-01-02 | Another |\n\n"
           "## Open for the user (2026-03-05)\n\n1. Which region?\n")
    said = _decisions(repo, log)
    assert said[:2] == ["- 2026-03-02: D2: No accounts", "- 2026-03-01: D1: Use postgres"]
    assert said[2].startswith("- Open for the user (2026-03-05): 1. Latest:") and "Which region?" in said[2]  # the newest section first
    assert said[3:] == ["- Also proposed: 1. Latest: 2026-01-02 — P2: Another"]


def test_the_decision_log_nearest_the_top(repo):
    for folder in (".trash", "Archive"):
        _write(repo, f"{folder}/Decision Log.md", "# Decision Log\n\n- 2026-04-01: dropped\n")
    assert _decisions(repo, "- 2026-03-01: kept\n") == ["- 2026-03-01: kept"]
    assert "trash" not in br.brief(repo, V, ["dropped"])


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


def test_a_brief_passes_over_what_is_no_note(repo):
    (repo / V / "Gone.md").symlink_to("nowhere.md")
    (repo / V / "folder.md").mkdir()
    assert "2 notes checked" in br.brief(repo, V)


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


def test_a_note_whose_code_does_not_parse_is_said_to_be_unchecked(repo):
    _sub(repo, "src/pkg/a.py", "return x", "return x +")
    trust = _part(br.brief(repo, V), "Which notes to trust")
    assert "- Not checked, because src/pkg/a.py can't be parsed: A.md, B.md" in trust and "not bound" not in trust


@pytest.mark.parametrize("about, found", [
    (["how the store keeps the state of a card"], ["Relay.md"]), (["cardStates"], ["Relay.md"]), (["expire"], ["Expired.md"]),
    (["./.github/workflows/ci.yml"], ["CI.md"]), ([".github/workflows/"], ["CI.md"]), (["art"], [])])
def test_a_task_finds_its_note(repo, about, found):
    (repo / ".github/workflows").mkdir(parents=True)
    (repo / ".github/workflows/ci.yml").write_text("on: push\n")
    _write(repo, "CI.md", "# CI\n\n`.github/workflows/ci.yml` runs it.\n")
    _write(repo, "Relay.md", "# Relay\n\nWhere each card's states are kept.\n")
    _write(repo, "Expired.md", "# Expired\n\nIt started then.\n")
    _write(repo, "Theory.md", "# Theory of the thing\n\nHow it is, and what the plan for it was.\n")
    _commit(repo)
    read = _part(br.brief(repo, V, about), "Read for")
    assert [l.split("`")[1] for l in read.split("\n") if l.startswith("- `")] == [f"{V}/{n}" for n in found]


@pytest.mark.parametrize("text, summary", [
    ('---\nsummary: ""\n---\n# T\n\nFirst one. Second.\n', "First one."), ("---\nsummary: |-\n  Kept\n  here.\ntags: [a]\n---\n", "Kept here."),
    ("---\nsummary: >\n  Folded.\n---\n", "Folded."), ("---\nsummary: It goes\n  on.\ntags: a\n---\n", "It goes on."),
    ("---\ndescription: 'It''s'\n---\n", "It''s"), ("# T\n\n```sh\nmake it\n```\n\nA line\nthat goes on. More.\n", "A line that goes on."),
    ("# T\n\n1. One.\n\n*As of today.*\n", "*As of today.*"), ("# T\n", "")])
def test_what_a_note_says_it_is_about(text, summary):
    assert br.Note("T.md", text).summary == summary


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
    assert (tmp_path / "CLAUDE.md").read_text().startswith("# Mine\n\n## Live documentation (asbuilt)") and not (tmp_path / "AGENTS.md").exists()


def test_a_new_vault_keeps_the_front_page_that_is_there(tmp_path):
    """An empty Home.md next to it is what `brief` would read instead."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "docs/vault").mkdir(parents=True)
    (tmp_path / "docs/vault/Start Here.md").write_text("# Shop\n\n## Current status\n\nSelling.\n")
    log = scaffold.new_vault(tmp_path, "docs/vault")
    assert not (tmp_path / "docs/vault/Home.md").exists() and any("Start Here.md" in l and l.startswith("keep") for l in log)
    assert "`docs/vault/Start Here.md`" in (tmp_path / "AGENTS.md").read_text() and "Selling." in br.brief(tmp_path, "docs/vault")


BLOCK_0_2 = """## Live documentation (livedocs)

Notes under `docs/vault/` are bound to the code they mention (names in backticks). A pre-commit gate blocks
any commit that changes code a note mentions until the note is reconciled: edit the note and commit
again (the commit stamps it), or if the note is still correct run
`livedocs stamp <note> --ack --reason "<why>"`, `git add -A`, and commit. New and edited notes are stamped
by the commit that contains them; nothing else to run. `livedocs affected` lists the notes your
uncommitted changes touch; `livedocs coverage` shows which claims are anchored. In notes, name symbols
(`getProjects()`, `Box.area`, `<ProjectCard />`): a path to a large module (over 600 lines) binds only
its default export, and a path to a small one binds the whole file, so every change to it asks again.
"""


def test_an_upgrade_replaces_its_own_instructions_and_nothing_else(tmp_path):
    p = tmp_path / "AGENTS.md"
    p.write_text("# Agents\n\nMine.\n\n" + BLOCK_0_2 + "Our own rule about `docs/vault/` notes.\n\n## Decisions\n\nAlso mine.\n")
    install.install_agents_block(tmp_path, "docs/vault")
    text = p.read_text()
    assert "asbuilt brief" in text and "livedocs" not in text and "{vault}" not in text
    assert text.startswith("# Agents\n\nMine.\n\n## Live documentation (asbuilt)\n\nBefore you start")
    assert text.endswith("\n\nOur own rule about `docs/vault/` notes.\n\n## Decisions\n\nAlso mine.\n")
    install.install_agents_block(tmp_path, "docs/vault")
    assert p.read_text() == text


def test_an_upgrade_keeps_instructions_somebody_rewrote(tmp_path):
    p = tmp_path / "AGENTS.md"
    p.write_text(BLOCK_0_2.replace("blocks\nany commit", "stops\nany commit"))
    w = install.Writer(tmp_path)
    install.install_agents_block(tmp_path, "docs/vault", w=w)
    assert "stops\nany commit" in p.read_text() and "`asbuilt affected`" in p.read_text()
    assert any("asbuilt brief" in l for l in w.log)


def test_an_upgrade_says_what_is_new_where_a_project_wrote_its_own_section(tmp_path):
    p = tmp_path / "CLAUDE.md"
    p.write_text("# Mine\n\n`livedocs stamp` the notes you change.\n")
    w = install.Writer(tmp_path)
    install.install_agents_block(tmp_path, "docs/vault", w=w)
    assert p.read_text() == "# Mine\n\n`livedocs stamp` the notes you change.\n"
    assert any("`livedocs` are now `asbuilt`" in l and "asbuilt brief" in l for l in w.log)
    p.write_text("# Mine\n\nRun `asbuilt brief` first.\n")
    w = install.Writer(tmp_path)
    install.install_agents_block(tmp_path, "docs/vault", w=w)
    assert not w.log
