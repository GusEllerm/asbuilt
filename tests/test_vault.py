"""What the notes of a vault say, and which note is what (`asbuilt.vault`). Nothing here needs git."""

import time

import pytest

from asbuilt import vault as vt
from asbuilt.config import MemoryConfig
from asbuilt.mentions import mentions

pytestmark = pytest.mark.unit


def _vault(folder, *notes, memory=vt.USUAL, **texts):
    """A vault with these notes; a text may be given by the note's name."""
    for rel in notes:
        p = folder / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texts.get(p.stem, f"# {p.stem}\n\nWords.\n"))
    return vt.Vault.load(folder, memory)


# --- what a text says

@pytest.mark.parametrize("text, summary", [
    ('---\nsummary: ""\n---\n# T\n\nFirst one. Second.\n', "First one."), ("---\nsummary: |-\n  Kept\n  here.\ntags: [a]\n---\n", "Kept here."),
    ("---\nsummary: >\n  Folded.\n---\n", "Folded."), ("---\nsummary: It goes\n  on.\ntags: a\n---\n", "It goes on."),
    ("---\ndescription: 'It''s'\n---\n", "It''s"), ("# T\n\n```sh\nmake it\n```\n\nA line\nthat goes on. More.\n", "A line that goes on."),
    ("# T\n\n1. One.\n\n*As of today.*\n", "*As of today.*"), ("# T\n", "")])
def test_what_a_note_says_it_is_about(text, summary):
    assert vt.Note("T.md", text).summary == summary


def test_a_section_ends_where_the_next_of_its_level_begins():
    text = "# T\n\n## One\n\na\n\n### Below\n\nb\n\n```sh\n# no heading\n```\n\n## Status ##\n\n## Where things stand\n\nc\n"
    assert [(s.title, s.level, s.start, s.end) for s in vt.sections(text)] == [
        ("T", 1, 1, 20), ("One", 2, 3, 14), ("Below", 3, 7, 14), ("Status", 2, 15, 16), ("Where things stand", 2, 17, 20)]
    assert vt.find(text, vt.STATUS).title == "Where things stand"  # the other has nothing in it
    assert vt.find("# Status\n\nThe whole note.\n", vt.STATUS) is None


def test_an_item_goes_on_until_the_next_one():
    lines = "- one\n  goes on\n  - its own detail\n- two\n\nA paragraph\nof two lines.\n\n| ID | What |\n|---|---|\n| 1 | a |\n".split("\n")
    assert [(i.start, i.end, i.text) for i in vt.items(lines, 10)] == [
        (10, 12, "- one goes on - its own detail"), (13, 13, "- two"), (15, 16, "A paragraph of two lines."), (20, 20, "| 1 | a |")]
    assert [vt.plain(t) for t in ("- two", "3. three", "## Four", "| 1 | a \\| b |")] == ["two", "three", "Four", "1 — a \\| b"]


def _status(*rows):
    return vt.sections("## Status\n\n" + "\n".join(rows) + "\n")[0]


def test_an_entry_is_as_old_as_its_newest_line():
    s = _status(*(f"- Entry {i} " + "goes on " * 50 + "\n  to its end." for i in range(6)))
    days = {0: 2, 1: 2, 2: 2, 3: 2, 4: 2}
    ages = {line: (float(days.get((line - 3) // 2, 1)), "c") for line in range(3, 15)} | {14: (3.0, "c")}  # the last line of the last entry
    shown, left = vt.entries(s, ages)
    assert [t[:7] for t in shown] == ["Entry 0", "Entry 1", "Entry 2", "Entry 5"] and left == 2


def test_a_status_entry_is_cut_only_if_the_space_is_needed():
    long = "- Carts " + "work well " * 100 + "to the end."
    assert vt.entries(_status(long), {})[0][0].endswith("to the end.")
    old = ["- **Next:** payments.", "- Release 1", "  - **Next**: refunds."]
    shown, left = vt.entries(_status(*old, *[long] * 5), {3: (1.0, "a"), 4: (1.0, "a"), 5: (1.0, "a")} | {n: (2.0, "b") for n in range(6, 11)})
    assert shown[:2] == ["**Next:** payments.", "**Next**: refunds."] and left == 2  # older than the rest, and shown all the same
    assert all(t.endswith(" …") for t in shown[2:])


def test_a_decision_without_a_date_has_that_of_its_line():
    log = "# Log\n\n- D1\n- D2\n- D3\n"
    noon = 1767268800.0  # 2026-01-01T12:00Z
    made, waiting = vt.decisions(log, lambda: {3: (noon, "a"), 4: (noon + 86400, "b")})
    assert made == [("2026-01-02", "D2"), ("2026-01-01", "D1")] and waiting == []  # nothing is known of the third

    def ages():
        raise AssertionError("asked git for the age of lines that have dates")
    assert vt.decisions("- 2026-01-01: D1\n- D2\n", ages)[0] == [("2026-01-01", "D1")]


def test_a_link_is_found_however_it_is_written():
    notes = [vt.Note(r, "") for r in ("Rules.md", "Design/Carts.md", "Old/Carts.md", "Start Here.md")]
    text = "[[carts#How|it]] [[Old/Carts]] [r](./Rules.md#x) [s](Start%20Here.md) [[Rules]] [[Nowhere]] [out](https://a.b/c)"
    assert [n.rel for n in vt.linked(text, notes)] == ["Design/Carts.md", "Old/Carts.md", "Rules.md", "Start Here.md"]


@pytest.mark.parametrize("task, found", [("how the store keeps the state of a card", ["Relay.md"]), ("cardStates", ["Relay.md"]), ("expire", ["Expired.md"]),
                                         ("art", []), ("what is it for", [])])
def test_a_task_finds_notes_by_its_words(task, found):
    notes = [vt.Note("Relay.md", "# Relay\n\nWhere each card's states are kept.\n"), vt.Note("Expired.md", "# Expired\n\nIt started then.\n"),
             vt.Note("Theory.md", "# Theory of the thing\n\nHow it is, and what the plan for it was.\n")]
    assert list(vt.scores(task, notes)) == found


# --- which note is what, by the names that vaults have

def test_what_is_no_note_of_a_vault(tmp_path):
    (tmp_path / "Gone.md").symlink_to("nowhere.md")
    (tmp_path / "folder.md").mkdir()
    v = _vault(tmp_path, "A.md", ".trash/B.md", ".obsidian/C.md", "Templates/D.md", "Old/Templates/E.md", "Old/F.md")
    assert list(v.notes) == ["A.md", "Old/F.md"]


@pytest.mark.parametrize("notes, home", [
    (["Status.md", "Start Here.md", "home.md"], "home.md"), (["README.md", "Index.md"], "Index.md"), (["Sub/Home.md", "Where.md"], "Where.md"),
    (["Sub/Home.md", "B.md"], None)])
def test_the_usual_home_note(tmp_path, notes, home):
    v = _vault(tmp_path, *notes, Where="# W\n\n## Status\n\nFine.\n")
    assert (v.home and v.home.rel) == home and not v.missing


def test_the_usual_decision_log_and_session_logs(tmp_path):
    v = _vault(tmp_path, "Archive/Decision Log.md", "Log/Decisions.md", "Decision.md", ".trash/Decisions.md",
               "Sessions/Sessions.md", "Sessions/1 Start.md", "Work sessions/2026/2 Carts.md", "Work sessions/2026/2026.md", "A session.md")
    assert v.decision_log.rel == "Decision.md" and [n.rel for n in v.session_logs] == ["Sessions/1 Start.md", "Work sessions/2026/2 Carts.md"]
    assert vt.Vault({}).decision_log is vt.Vault({}).home is None


def test_a_note_that_only_says_what_its_folder_is():
    long = "It says it all. " * 50
    said = lambda rel, text, memory=vt.USUAL: vt.is_folder_note(vt.Note(rel, text), memory)
    assert said("Design/Design.md", "Short.") and not said("Design/Design.md", long) and not said("Design/Carts.md", "Short.")
    assert said("Sessions/Sessions.md", long) and not said("Journal/Journal.md", long)
    assert said("Journal/Journal.md", long, MemoryConfig(sessions_dir="Journal"))


# --- and by the settings

NOTES = ("Home.md", "Decision Log.md", "Sessions/1 Start.md", "Templates/T.md", "docs/Front page.md", "docs/adr/Log.md", "docs/journal/2 Carts.md",
         "docs/journal/journal.md", "docs/journal/2026/3 Pay.md", "docs/journal2/4 No.md", "old/docs/journal/5 No.md", "docs/forms/F.md", "old/docs/forms/G.md")


@pytest.mark.parametrize("slash", ["", "/"])
@pytest.mark.parametrize("dot", ["", "./"])
def test_a_vault_with_names_of_its_own(tmp_path, slash, dot):
    memory = MemoryConfig(f"{dot}docs/Front page.md", f"{dot}docs/adr/Log.md", f"{dot}docs/journal{slash}", f"{dot}docs/forms{slash}")
    v = _vault(tmp_path, *NOTES, memory=memory)
    assert (v.home.rel, v.decision_log.rel, [n.rel for n in v.session_logs]) == \
        ("docs/Front page.md", "docs/adr/Log.md", ["docs/journal/2 Carts.md", "docs/journal/2026/3 Pay.md"])
    assert set(NOTES) - set(v.notes) == {"docs/forms/F.md"} and not v.missing  # and `Templates/` is a folder like others then


def test_one_setting_leaves_the_others_as_they_were(tmp_path):
    usual = _vault(tmp_path, *NOTES)
    assert (usual.home.rel, usual.decision_log.rel, [n.rel for n in usual.session_logs]) == ("Home.md", "Decision Log.md", ["Sessions/1 Start.md"])
    for key, said in {"home": "docs/Front page.md", "decision_log": "docs/adr/Log.md", "sessions_dir": "docs/journal", "templates_dir": "docs/forms"}.items():
        v = vt.Vault.load(tmp_path, MemoryConfig(**{key: said}))
        same = {"home": v.home.rel == "Home.md", "decision_log": v.decision_log.rel == "Decision Log.md",
                "sessions_dir": len(v.session_logs) == 1, "templates_dir": "Templates/T.md" not in v.notes}
        assert {k for k, unchanged in same.items() if not unchanged} == {key}


def test_a_setting_that_leads_nowhere_finds_nothing_else_instead(tmp_path):
    memory = MemoryConfig("Hom.md", "Sessions", "Session", "Template")
    v = _vault(tmp_path, *NOTES, memory=memory)
    assert v.home is v.decision_log is None and v.session_logs == [] and "Templates/T.md" in v.notes
    assert v.missing == {"memory.home": "Hom.md", "memory.decision_log": "Sessions", "memory.sessions_dir": "Session", "memory.templates_dir": "Template"}
    assert not _vault(tmp_path / "new", "Log/Log.md", "T/N.md", memory=MemoryConfig(sessions_dir="Log", templates_dir="T")).missing  # no log yet
    hidden = MemoryConfig(home=".trash/Home.md", decision_log="Templates/T.md")
    assert not vt.Vault.load(tmp_path, hidden).home and not vt.Vault.load(tmp_path, hidden).decision_log


def test_what_else_is_among_the_session_logs_is_none_of_them(tmp_path):
    memory = MemoryConfig("Log/Here.md", "Log/Decisions.md", "Log", "Log/Forms")
    v = _vault(tmp_path, "Log/Decisions.md", "Log/1 Start.md", "Log/Here.md", "Log/Forms/New log.md", memory=memory)
    assert [n.rel for n in v.session_logs] == ["Log/1 Start.md"] and not vt.is_session_log("Log/Forms/New log.md", memory)  # as on another branch


@pytest.mark.parametrize("memory, folder", [(vt.USUAL, "Sessions"), (MemoryConfig(sessions_dir="Log"), "Log")])
def test_what_has_a_usual_name_among_the_session_logs_is_none_of_them(tmp_path, memory, folder):
    """The path may come from another branch, where nothing has left out the templates and what is in the trash."""
    others = [f"{folder}/Templates/Session log.md", f"{folder}/.trash/2026-12-01.md", f".trash/{folder}/2026-12-01.md", f"{folder}/Decision Log.md"]
    assert [rel for rel in [f"{folder}/2026-12-01.md", *others] if vt.is_session_log(rel, memory)] == [f"{folder}/2026-12-01.md"]
    v = _vault(tmp_path, f"{folder}/2026-12-01.md", *others, memory=memory)
    assert v.decision_log.rel == f"{folder}/Decision Log.md" and [n.rel for n in v.session_logs] == [f"{folder}/2026-12-01.md"]
    named = MemoryConfig(sessions_dir=folder, decision_log="adr/Log.md", templates_dir="forms")  # with those said, the usual names are names like others
    assert vt.is_session_log(f"{folder}/Decision Log.md", named) and vt.is_session_log(f"{folder}/Templates/Session log.md", named)


@pytest.mark.parametrize("memory, homes", [
    (vt.USUAL, {"Home.md", "start here.md", "INDEX.md"}), (MemoryConfig(home="docs/Front page.md"), {"docs/Front page.md"}),
    (MemoryConfig(home="./Home.md"), {"Home.md"}), (MemoryConfig(home="docs/Home.md"), {"docs/Home.md"})])
def test_which_note_is_the_home_note(memory, homes):
    every = {"Home.md", "start here.md", "INDEX.md", "docs/Front page.md", "docs/Home.md", "A.md", "Home page.md"}
    assert {n for n in every if vt.is_home(n, memory)} == homes == {n for n in every if vt.is_home(f"./{n}", memory)}


def test_only_a_note_is_a_home_note_or_a_decision_log():
    assert vt.is_decision_log("./Decision Log.md") and vt.is_decision_log("adr/decisions.md")
    assert not any(vt.is_home(n) or vt.is_decision_log(n) for n in ("Home.txt", "Home", "Decision Log.txt", "Decisions"))


def test_a_name_in_the_other_unicode_form_is_the_same_name():
    """A Mac keeps the one that a program gave it, and people type the other."""
    composed, apart = "Caf\u00e9/Log.md", "Cafe\u0301/Log.md"
    for said, there in ((composed, apart), (apart, composed)):
        assert vt.is_home(there, MemoryConfig(home=said)) and vt.is_decision_log(there, MemoryConfig(decision_log=said))
        assert vt.is_session_log(there, MemoryConfig(sessions_dir=said.split("/")[0])) and vt.is_template(there, MemoryConfig(templates_dir=said.split("/")[0]))


def test_a_link_and_a_task_find_a_name_in_the_other_unicode_form():
    one, two = "R\u00e9sum\u00e9", "Re\u0301sume\u0301"
    for disk, said in ((one, two), (two, one)):
        note = vt.Note(f"Design/{disk}.md", "# T\n")
        for link in (f"[[{said}]]", f"[[Design/{said}|it]]", f"[it](Design/{said}.md)"):
            assert vt.linked(link, [note]) == [note]
        assert vt.scores(f"the {said}", [note]) == {note.rel: 4} and vt.words(said) == vt.words(disk) == {one.lower()}


def test_the_limit_for_a_home_note_is_said_in_one_place():
    assert vt.HOME_MAX_WORDS == MemoryConfig().home_max_words == 2000


# --- a task's words, by section

def _ranked(task, **notes):
    return [(h.note.rel, h.heading, h.line) for h in vt.rank_sections(task, [vt.Note(f"{name}.md", text) for name, text in notes.items()])]


@pytest.mark.unit
def test_a_note_is_found_by_its_best_section():
    long = "# Relay\n\nIt passes messages on.\n\n## Limits\n\nA card waits for a day.\n\n### Of a card\n\nA card is 4 kB, and a big card is refused.\n"
    assert _ranked("how big can a card be", Relay=long, Other="# Other\n\nNothing here.\n") == [("Relay.md", "Of a card", 9)]
    assert _ranked("a big card", Relay=long + "\n## Later\n\nWhat a card may be one day.\n") == [("Relay.md", "Of a card", 9)]
    assert _ranked("messages", Relay=long) == [("Relay.md", "Relay", 1)]
    assert _ranked("limits", Relay=long) == [("Relay.md", "Limits", 5)]  # a section has only what is right below its heading
    assert _ranked("", Relay=long) == _ranked("how is the", Relay=long) == _ranked("zebra", Relay=long) == []
    assert _ranked("card") == _ranked("card", Empty="") == []


@pytest.mark.unit
@pytest.mark.parametrize("above", ["", "\n \n", "---\nowner: treasury\n---\n\n", "---\nsummary:\ntags:\n---\n"])
def test_nothing_above_the_first_heading_is_no_section(above):
    """It would have the note's name and no more, and so be the shortest one with it."""
    long = "# Relay\n\nIt passes messages on.\n\n## Limits\n\nA card waits for a day.\n"
    first = above.count("\n") + 1
    assert _ranked("relay", Relay=above + long) == [("Relay.md", "Relay", first)]
    assert [(heading, line) for heading, line, _ in vt._chunks(vt.Note("Relay.md", above + long))] == [("Relay", first), ("Limits", first + 4)]
    assert _ranked("hello", Relay=above + "Hello.\n\n" + long) == [("Relay.md", "", 1)] == _ranked("relay", Relay=above)  # and this is one


@pytest.mark.unit
def test_what_stands_above_the_first_heading_has_the_name_the_summary_and_the_tags():
    note = "---\nsummary: >\n  Where the ledger\n  is kept.\ntags:\n  - billing\n  - monthly\nowner: treasury\n---\nInvoices go out on Fridays.\n\n# Till\n\nCash.\n"
    for task in ("ledger", "billing", "monthly", "fridays"):
        assert _ranked(task, Counter=note) == [("Counter.md", "", 1)], task
    assert _ranked("counter", Counter="Cash.\n") == [("Counter.md", "", 1)]
    assert _ranked("counter", Counter=note) == [("Counter.md", "Till", 12)]  # each section has the note's name, and this is the shortest
    assert _ranked("treasury", Counter=note) == []  # the rest of the frontmatter says nothing of the subject
    assert _ranked("billing", Counter="---\ntags: [billing, x]\n---\n# Till\n") == [("Counter.md", "", 1)]


@pytest.mark.unit
@pytest.mark.parametrize("opens, closes, inside", [
    ("```sh", "```", "# deploy the site"), ("~~~", "~~~", "# deploy the site"), ("~~~ sh `x`", "~~~~", "```\n# deploy the site"),
    ("- ```sh", "  ```", "  # deploy the site"), ("  1. ~~~", "     ~~~", "# deploy the site"), ("* ```", "```", "- ```\n# deploy the site"),
    ("````md", "````", "```\n# deploy the site\n```"), ("```", "```  ", "~~~\n# deploy the site\n``` sh"), ("   ```", "  ```", "# deploy the site")])
def test_a_comment_in_a_code_block_is_no_heading_and_is_found(opens, closes, inside):
    note = f"# Site\n\n## Running it\n\n{opens}\n{inside}\n{closes}\n\n## After that\n\nWait.\n"
    assert _ranked("deploy", Site=note) == [("Site.md", "Running it", 3)]
    assert _ranked("wait", Site=note) == [("Site.md", "After that", note[:note.index("## After")].count("\n") + 1)]


@pytest.mark.unit
def test_code_in_a_line_and_a_block_that_never_ends():
    assert _ranked("wait", N="# N\n\n```x``` is code in a line.\n\n## After\n\nWait.\n") == [("N.md", "After", 5)]
    assert _ranked("wait", N="# N\n\n    ```\n\n## After\n\nWait.\n") == [("N.md", "After", 5)]  # four spaces make it code already
    assert _ranked("wait", N="# N\n\n```\n\n## After\n\nWait.\n") == [("N.md", "N", 1)]


@pytest.mark.unit
@pytest.mark.parametrize("text, line", [
    ("# N\n", 1), ("---\n# a comment\nsummary: x\n---\n\nHello.\n\n# N\n", 8), ("~~~\n# x\n~~~\n# N\n", 4), ("## N\n\n# M\n", 0), ("Hello.\n", 0), ("", 0),
    ("\n\n# N\n", 3), ("Hello.\n\n## N\n\n# M\n", 0), ("# N\n\n# M\n", 1), ("---\nsummary: x\n---\n## N\n\n# M\n", 0)])
def test_where_the_title_of_a_note_is(text, line):
    assert vt.title_line(vt.Note("N.md", text)) == line


@pytest.mark.unit
def test_the_words_of_a_text_as_they_are_counted():
    assert vt._terms("The caches: cached, or caching. `cache_key`, class 2, of A") == ["cache", "cach", "cach", "cache", "key", "class"]
    assert vt._terms("Cafe\u0301s naïve ÉTÉ") == ["café", "naïve", "été"]
    assert vt._terms("ring bed this gas") == ["ring", "bed", "gas"]  # too short to be an ending


@pytest.mark.unit
@pytest.mark.parametrize("task", ["café", "cafe\u0301", "CAFÉ", "cafés"])
def test_an_accent_is_the_same_in_either_form(task):
    assert _ranked(task, A="# A\n\nThe cafe\u0301 opens.\n", B="# B\n\nThe café opens.\n") == [("A.md", "A", 1), ("B.md", "B", 1)]
    assert _ranked("cafe", A="# A\n\nThe café opens.\n") == []


@pytest.mark.unit
def test_a_rare_word_says_more_and_a_long_section_less():
    notes = {f"N{i}": f"# N{i}\n\nThe card is kept.\n" for i in range(5)}
    assert _ranked("card relay", **notes, N9="# N9\n\nThe relay is kept.\n")[0][0] == "N9.md"
    filler = " ".join(f"word{i}" for i in range(300))
    assert [n for n, *_ in _ranked("relay", A=f"# A\n\nA relay. {filler}\n", B="# B\n\nA relay.\n")] == ["B.md", "A.md"]
    assert [n for n, *_ in _ranked("relay", B="# B\n\nA relay.\n", A="# A\n\nA relay.\n")] == ["A.md", "B.md"]  # equal, so by name


@pytest.mark.unit
def test_a_long_question_is_answered_by_the_words_that_only_one_note_has():
    notes = {"Relay": "# Relay\n\n## Retries\n\nA message that fails is sent again after a minute, three times.\n",
             "Cards": "# Cards\n\nA card is a message with a colour.\n", "Home": "# Home\n\nThe service sends messages and cards.\n"}
    question = "When the service cannot deliver a message to somebody, how many times is it sent again, and how long after it fails does that happen?"
    assert _ranked(question, **notes)[0] == ("Relay.md", "Retries", 3) == _ranked("retries", **notes)[0]


# --- the pull requests that a note calls open

URL = "https://github.com/globus-labs/hpc-bridge"


def _open(text):
    return [(pr.number, pr.line) for pr in vt.open_prs(text)]


@pytest.mark.unit
@pytest.mark.parametrize("text", [
    "PR #51 (open)", "PR #51, which is (open)", "open PR #51", "pull request #51 is pending", "- [ ] wait for PR #51", f"[#51]({URL}/pull/51) (open)",
    "PR owner/repo#51 (draft)", "PR repo#51 (WIP)", "PULL REQUEST #51 IS OPEN", "PR#51 (open)", f"{URL}/issues/51 is open",
    # as notes write it: with marks, in brackets, with a cell or a few words between
    f"> [!note] In flight (PR [#51]({URL}/issues/51), open)", f"- **In flight — PR [#51]({URL}/issues/51) (open):** six scenarios",
    "*(PR #51, open, caps that at 3)*", "- **PR #51 — OPEN** (`feat/x`): six", "[PR #51 (open)](https://github.com/o/r/pull/51)", "| PR #51 | add gauges | open |",
    "PR #51: add gauges (open)", "PR #51 (add gauges) — open", "PR #51 for the new store is still pending", "The fix (PR #51, still open) helps",
    "PR #51 (open since Monday)", "PR #51 is green and still open", "the open upstream PR #51", "Status: open — PR #51", "**In flight** (PR #51): the store",
    # not merged, or what waits for it
    "unmerged PR #51", "PR #51 is not yet merged", "PR #51 hasn't merged", "PR #51 is approved but not merged", "PR #51 is open and will be merged tomorrow",
    "PR #51 — waiting on CI", "PR #51 awaiting merge", "PR #51 is under review", "blocked on PR #51", "waiting for the review of PR #51", "Waiting for review: PR #51",
    "after PR #51 merges, bump the pin", "- [ ] once PR #51 is merged, tag it", "1. [ ] PR #51", "* [ ] Review and merge PR #51"])
def test_a_pull_request_that_a_note_calls_open(text):
    assert _open(text) == [(51, 1)]
    assert _open(f"---\nsummary: x\n---\n# T\n\nWords.\n\n{text}\n\nMore.\n") == [(51, 8)]


@pytest.mark.unit
@pytest.mark.parametrize("text", [
    "merged PR #51", "Fixed in PR #51", "See PR #12", "issue #51", "issue #51 (open)", "#51 (open)", "PR 51 (open)", f"{URL} is open, see PR #51",
    # quoted, done or struck out
    "`#51 (open)`", "``PR #51 (open)``", "`PR #51` (open)", "[[2026 PR #51 open]]", "- [x] PR #51 (open)", "- [X] PR #51\n  (open)", "~~PR #51 (open)~~",
    "```\nPR #51 (open)\n```", "~~~~\nPR #51 (open)\n~~~\nPR #51 (open)\n~~~~", "> ```\n> PR #51 (open)\n> ```", "---\nstatus: PR #51 (open)\n---\n",
    # it isn't any more
    "PR #51 is no longer open", "PR #51 isn't open any more", "no longer waiting on PR #51", "PR #51 (open) was merged on 3 Dec", "PR #51 was open for two weeks",
    "after PR #51 merged, we moved", "PR #51 has landed; the docs are open",
    # something else is open
    "The questions from PR #51 are still open", "The remarks in PR #51's review are still open", "See PR #51 for the open questions",
    "PR #51 adds an open-file limit", "PR #51 fixes the pending queue", "PR #51: draft release notes", "PR #51 added the store. Still open: the docs.",
    "PR #51 built the store but the docs are still open", "we never need pending results at teardown (PR #51).", "The settings (an open panel, a list) are PR #51.",
    f"- leaves the file open ([#51]({URL}/pull/51))", "- PR #51\n- open", "PR #51\n\nopen",
    "## PR #51\nOpen: the docs."])
def test_a_pull_request_that_a_note_does_not_call_open(text):
    assert _open(text) == []


@pytest.mark.unit
def test_what_is_said_of_one_pull_request_is_not_said_of_its_neighbour():
    assert _open("PRs #50, #51 and #52 are open") == [(50, 1), (51, 1), (52, 1)] == _open("Open PRs: #50, #51, #52")
    assert _open("PR #50 (merged), PR #51 (open)") == _open("PR #51 (open), PR #50 (merged)") == _open("open PR #51 replaces PR #50") == [(51, 1)]
    assert _open("PR #51 (open), merged PR #50") == _open("That one is merged. PR #51 (open). And that is closed.") == [(51, 1)]
    assert _open("PR #510 (open), not PR #51") == [(510, 1)]


@pytest.mark.unit
def test_a_sentence_can_go_on_in_the_next_line_and_a_task_in_its_details():
    assert _open("The work waits on\nPR #51 (open), and PR #52 is still\nopen.\n") == [(51, 2), (52, 2)]
    assert _open("- [x] The release\n  waits for PR #50.\n  - PR #51 (open)\n- [ ] Next\n  is PR #52.\n") == [(51, 3), (52, 5)]
    assert _open("PR #51 (open). Again: PR #51 (open)\nand PR #51 (open)\n") == [(51, 1), (51, 2)]  # once a line


@pytest.mark.unit
@pytest.mark.parametrize("text, hint", [
    (f"[#51]({URL}/pull/51) (open)", "hpc-bridge"), (f"PR [#51]({URL}/issues/51) (open)", "hpc-bridge"), ("open PR owner/repo#51", "repo"),
    ("open PR repo#51", "repo"), ("open PR #51", None), (f"open PR #51. It is {URL}/pull/51", "hpc-bridge"),  # wherever the note says it
    ("open PR #51, unlike one/a#51 and two/b#51", None), ("open PR other-one/site.github.io#51", "site.github.io")])
def test_the_repository_that_a_note_says_a_pull_request_is_in(text, hint):
    assert {pr.repo_hint for pr in vt.open_prs(text) if pr.number == 51} == {hint}


@pytest.mark.unit
def test_the_address_behind_a_number_says_whose_it_is():
    """Also if the note has that number in a second repository: then the number alone is nobody's."""
    theirs, ours = "[PR #51](https://github.com/other/repo/pull/51) (open)", f"Unlike {URL}/pull/51."
    for text in (f"{theirs}\n\n{ours}", f"{ours}\n\n{theirs}"):
        assert [(pr.repo_hint, pr.snippet) for pr in vt.open_prs(text)] == [("repo", "PR #51 (open)")]
    assert [pr.repo_hint for pr in vt.open_prs(f"PR #51 (open)\n\n{theirs}\n\n{ours}")] == [None, "repo"]


@pytest.mark.unit
def test_the_words_that_show_where_it_is_said():
    def says(text):
        return [pr.snippet for pr in vt.open_prs(text)]
    assert says(f"> [!note] In flight (PR [#51]({URL}/issues/51), open)\n> Two changes ride on it. More.") == ["In flight (PR #51, open) Two changes ride on it."]
    assert says("- [ ] **Wait** for PR #51") == ["Wait for PR #51"]
    assert says(f"Then [the gauges]({URL}/pull/51) (open), which show how much is kept, how old it is and who asked for it.") == [
        "Then the gauges (open), which show how much is kept, how old it is and who asked for it."]
    long = says(f"{'word ' * 40}and PR #51 (open) goes {'on ' * 60}")[0]
    assert long.startswith("… ") and "PR #51 (open) goes on" in long and long.endswith("…") and len(long) <= 101


@pytest.mark.unit
@pytest.mark.parametrize("text", ["PR #51. " * 5000, "[[" * 20000 + " PR #51", "PR #51 " + "(" * 20000 + "x open", "PR #51 " + "for a b c d e " * 10000 + "open"],
                         ids=["sentences", "links", "brackets", "words"])
def test_a_long_line_takes_no_time(text):
    start = time.perf_counter()
    vt.open_prs(text)
    assert time.perf_counter() - start < 2  # a few hundredths; it was seconds when each was looked for again from the start


# --- blocks, and which of them an edit touched

BLOCKS = """---
summary: x
---
# Title
Straight below,
on two lines.

- one
  goes on
- two
  1. below it

| a | b |
|---|---|
| c | d |
```py
x = 1

- not an item
```
Straight below that.

> [!note] Quoted
> on two lines
>
> - an item
>   goes on

~~~
```
# no heading
~~~
"""


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
def test_the_blocks_of_a_note_and_their_lines(end):
    assert vt.block_spans(BLOCKS.replace("\n", end)) == [
        (4, 4), (5, 6), (8, 9), (10, 10), (11, 11), (13, 13), (14, 14), (15, 15), (16, 20), (21, 21), (23, 24), (26, 27), (29, 32)]


@pytest.mark.parametrize("text, spans", [
    ("", []), ("\n \n", []), ("---\na: b\n---\n", []), ("a", [(1, 1)]), ("a\n```\nnever closed\n\nb", [(1, 1), (2, 5)]),
    ("- ```py\n  x = 1\n  ```\n  after it\n- b", [(1, 3), (4, 4), (5, 5)]),
    ("a\x0cb\n\nc", [(1, 2), (4, 4)]),  # a form feed ends a line for `mentions`, so it does here
])
def test_the_blocks_of_an_odd_note(text, spans):
    assert vt.block_spans(text) == spans


@pytest.mark.parametrize("text", [BLOCKS, "a\x0cb `x_y`\n\n`x_y`", "\u2028a\n\n`x_y`\x85`x_y`"])
def test_every_mention_is_in_a_block(text):
    spans = vt.block_spans(text)
    assert all(any(a <= m.line <= b for a, b in spans) for m in mentions(text))


def _touched(old, new):
    """The blocks that an edit touched, by their text, with a space for each line's end."""
    lines = new.splitlines()
    return [" ".join(lines[a - 1:b]) for a, b in sorted(vt.touched_blocks(old, new))]


@pytest.mark.parametrize("old, new, touched", [
    ("a\n\nb\n", "a\n\nb\n", []),
    ("a\n\nb\n", "a\n\nB\n", ["B"]),
    ("a\nb\nc\n\nd\n", "a\nB\nc\n\nd\n", ["a B c"]),  # a block is one thing: whoever changes a line of it has read it
    ("a\n\nb\n", "new\n\na\n\nb\n", ["new"]),  # the others only moved
    ("a\n\nb\n", "a\n\nnew\n\nb\n", ["new"]),
    ("- a\n- b\n", "- a\n- new\n- b\n", ["- new"]),
    ("a\n\nb\n", "a\nmore\n\nb\n", ["a more"]),
    ("a\nb\n", "a\n\nb\n", []), ("a\nb\n", "a\n\nnew\n\nb\n", ["new"]),  # one that is two now says what it did
    ("# A\n\na\n", "# B\n\na\n", ["# B"]),
    ("| a | b |\n|---|---|\n| c | d |\n| e | f |\n", "| a | b |\n|---|---|\n| c | D |\n| e | f |\n", ["| c | D |"]),
    ("a\n\n```\nx\n\ny\n```\n\nb\n", "a\n\n```\nx\n\nY\n```\n\nb\n", ["``` x  Y ```"]),
    ("a\n\n~~~\nx\n~~~\nb\n", "a\n\n~~~\nx\n~~~\nB\n", ["B"]),
    ("a\n\n~~~\nx\n~~~\nb\n", "a\n\n~~~\nx\nmore\n~~~\nb\n", ["~~~ x more ~~~"]),
])
def test_an_edit_touches_the_blocks_that_it_changes(old, new, touched):
    assert _touched(old, new) == touched
    assert _touched(old.replace("\n", "\r\n"), new) == _touched(old, new.replace("\n", "\r\n")) == touched  # line ends say nothing


@pytest.mark.parametrize("old, new", [("a\n\nb  \n", "a \n\nb\n"), ("a\n\nb", "a\n  \nb\n\n"), ("---\nupdated: 1\n---\na\n", "---\nupdated: 2\nmore: x\n---\na\n"),
                                      ("a\n", "---\nnew: x\n---\na\n"), ("---\nnew: x\n---\na\n", "a\n")])
def test_spaces_at_the_end_of_a_line_and_the_frontmatter_touch_nothing(old, new):
    """`stamps.note_hash` leaves the same out."""
    assert _touched(old, new) == []


@pytest.mark.parametrize("old, new, touched", [
    ("a\nb\nc\n\nd\n", "a\nc\n\nd\n", ["a c"]),  # from inside a block,
    ("x\n\na\nb\nc\n\nd\n", "x\n\nb\nc\n\nd\n", ["b c"]),  # its beginning
    ("x\n\na\nb\nc\n\nd\n", "x\n\na\nb\n\nd\n", ["a b"]),  # and its end
    ("a\nb\n\nc\n", "a\n", ["a"]),  # with all that followed
    ("a\n\nb\nc\n", "c\n", ["c"]),
    ("a\n\nb\n", "a\nb\n", ["a b"]),  # two that are one now
    ("a\n\nb\n\nc\n", "a\n\nc\n", []),  # a whole one: what was next to it says what it did
    ("- a\n- b\n- c\n", "- a\n- c\n", []),
    ("| a |\n|---|\n| b |\n| c |\n", "| a |\n|---|\n| c |\n", []),
    ("a\n- b\n- c\nd\n", "a\n- c\nd\n", []),
    ("# H\na\n\nb\n", "# H\n\nb\n", []),
    ("a\n```\nx\n```\nb\n", "a\nb\n", ["a b"]),
    ("- a\n  goes on\n- b\n- c\n", "- a\n- B\n- c\n", ["- a", "- B"]),  # its end went and the next one changed: one step for difflib
    ("- a\n- b\n- c\n  goes on\n", "- a\n- B\n  goes on\n", ["- B   goes on"]),
    ("- a\n- b\nc\nd\n", "- a\n\nnew\n\nd\n", ["new", "d"]),
    ("# H\n\na\nb\n\na\nc\n", "# H\n\na\nc\n", []),  # one that began like the next
    ("a\n\nb\n\n```\nx\n```\n\n```\ny\n```\n", "a\n\nb\n\n```\ny\n```\n", []),
    ("x\n\na\nb\n\ny\n", "a\n\nb\n", []),  # one was split, and those around it went
    ("a\n\nb\n\nc\n", "a\nb\n\nc\n", ["a b"]),  # only an empty line went, and two are one now
    ("```\na\n\nb\n```\n", "```\na\nb\n```\n", ["``` a b ```"]), ("```\na\n```\n\n```\nb\n```\n", "```\na\n```\n```\nb\n```\n", ["``` a ``` ``` b ```"]),
])
def test_what_went_touches_only_the_block_that_it_was_of(old, new, touched):
    assert _touched(old, new) == touched


def test_a_long_note_is_compared_line_by_line():
    """In 200 lines or more, difflib passes over those that are there often (`autojunk`), and here all of them would count as new."""
    rows = ["| `flush()` | yes |"] * 300
    assert _touched("\n".join(["| a | b |", *rows, "| c | d |"]), "\n".join(["| A | b |", *rows, "| c | D |"])) == ["| A | b |", "| c | D |"]
    assert _touched("One.\n\n" + "so on\n" * 300, "so on\n" * 150 + "\n" + "so on\n" * 150) == []


@pytest.mark.parametrize("was, now, touched", [
    ("### Notes\n\n---\n\nNone.", "### Lifecycle\n\n---\n\nNone.", ["### Lifecycle"]),
    ("---\n\nNone.", "***\n\nNone.", ["***"]),
    ("### Notes\n\nNone.", "None.", []),
])
def test_what_stands_in_a_note_more_than_once_hides_nothing_between(was, now, touched):
    """The same lines come again below the paragraphs, and a match with those would leave out all that is between."""
    between = "\n\n".join(f"Paragraph {n} is about `f{n}()`." for n in range(50))
    old = f"# N\n\n{was}\n\n{between}\n\n{was}\n"
    assert _touched(old, f"# N\n\n{now}\n\n{between}\n\n{was}\n") == touched
    assert _touched(old, f"# N\n\n{was}\n\n{between}\n\n{now}\n") == touched


def test_a_long_note_that_is_mostly_new_takes_no_time():
    """By the processor's time, so that a busy machine is no reason to fail. With its empty lines compared, it took 19 seconds."""
    old = "\n\n".join(f"Paragraph {n} as it was." for n in range(800))
    new = "\n\n".join(f"Paragraph {n} as it {'was' if n == 7 else 'is'}." for n in range(800))
    start = time.process_time()
    assert len(vt.touched_blocks(old, new)) == 799
    assert time.process_time() - start < 3
