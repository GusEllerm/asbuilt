---
type: results
status: active
authority: log
summary: "Where wrong statements get into gated notes, and what stops them. 28 commits wrote at least 93 with their own edits. A rule in AGENTS.md got 83% of the known ones corrected, against 48% without it. A stop that lists the lines an edit left got 75% of the stale ones there. Other wording of the gate's message changed little. Why 0.8.0 is as it is."
created: 2026-12-26
updated: 2026-12-26
reviewed: 2026-12-26
tags: [live-docs, results, gate]
---

# Commit Checks 2026-12

> **Provenance:** three experiments (trail runs 7, 8 and 9) by a research session of the user, outside this repository, on 2026-12-25 and 26. This is a summary of its reports. The raw data isn't here. Only the replay under "How often it stops" was made in this repository. Why D67 is as it is.

## Setup

[[Note Audits 2026-12]] found about five faults in each note that had passed the gate. These runs ask where such faults get in, and what would stop them at the commit. All three use the same 30 real commits of three gated projects, at which the gate asks about 138 notes. Agents got each commit again and had to bring it through.

| Run | What was compared | Size |
|---|---|---|
| 7 | Five messages of the gate, from today's to one that wants an answer for each paragraph | 360 replays (300 by Sonnet, 60 by Opus) |
| 8 | A check of what the commit's own edit wrote, by the agent that commits or by a fresh one | 388 checks (276 by Opus, 112 by Sonnet) |
| 9 | A rule in `AGENTS.md`, a stop, or both, for the new text and for the lines that the edit left | 486 checks, most by Opus |

Runs 8 and 9 have the 28 commits that edit a note the gate asks about, with their authors' edits in place. What is wrong was settled first, and the corrections were judged blind. Numbers in brackets are 95% intervals from drawing the commits again.

## Where the errors get in

- **Edits write new ones.** The authors' edits in the 28 commits wrote at least 93 wrong statements into 69 notes. Run 7 had found 27 of them. Run 8 found 66 more, 19 of those serious. Shares are given for the 27, which were known before any check, and for all 93, which favour the checks a little.
- **Edits leave old ones.** Of the 53 wrong statements that the authors left in run 7, 38 were in notes that they edited in the same commit, and only 5 in notes that they acked. An edit counts as the answer for the whole note.
- **Where the 38 stand:** 6 in paragraphs that the edit changed, 14 in untouched ones that name code which the commit changed, and 18 in untouched ones that name none. asbuilt can point at the 14, and at none of the 18.

## What didn't help

- **Another message at the gate (run 7).** With each claim beside the diff of its code, Sonnet corrected 67% of the wrong statements and not 64% (+3.4 points, 0.0 to 7.0), and Opus 76% either way. The bar was 10 points. It saved look-ups. To ask for an answer for each paragraph as well probably made it worse (−6.4 points against the claims alone, −11.7 to −1.2). This closes the lead in [[Note Audits 2026-12#A lead for later]].
- **A rule against acks in batches (run 7).** A known wrong statement was left in 13 of 169 notes acked together (8%), and in 38 of 194 acked alone (20%).
- **Code packed beside the new sentences (run 8).** No better than a plain `git diff --staged` of the notes (−1.9 points, −5.5 to 2.8), for as many tokens.

## Checking what was written

Run 8, with the plain diff:

| | Of the 27 | Of all 93 | Tokens per check |
|---|---|---|---|
| Opus, the agent that commits | 87% (76 to 95) | 69% | 17,300 |
| Opus, a fresh agent | 96% (90 to 100) | 78% | 30,000 |
| Sonnet, the agent that commits | 56% (40 to 68) | 40% | 10,400 |
| Sonnet, a fresh agent | 78% (56 to 94) | 60% | 18,100 |

- **A fresh agent finds more,** for 1.7 times the tokens. Over the plain diff and the packed code together that is 5.6 points with Opus (1.1 to 11.5), where the bar was 10, and 17 points with Sonnet (2 to 35), from one round.
- **The check does a little harm.** In 56 checks that corrected 147 real errors, it changed 3 statements that were right. A closer look found about one new error for every 18 corrected.

## Rule or stop

Run 9, Opus, after about 79,000 tokens of reading other code:

| | New text: of the 27 / of all 93 | Untouched text: of the 14 / of all 43 | Tokens per commit |
|---|---|---|---|
| No rule, no stop | 48% (19 to 71) / 22% | 0% / 0% | 7,200 |
| A rule for both, no stop | 83% (70 to 93) / 61% | 46% (29 to 63) / 22% | 20,600 |
| A rule for both, and one stop for both | 85% (69 to 95) / 61% | 64% (32 to 89) / 45% | 23,400 |
| **A rule for the new text, and a stop that lists the lines** | 80% (63 to 92) / 54% | 75% (50 to 94) / 57% | 21,900 |

The 43 are the 14 and the 29 more that run 8 found in untouched paragraphs that name changed code.

- **New text needs no stop.** Opus followed the rule at all 168 commits, although it stood 138,000 tokens back on average, and up to 221,000. Sonnet followed it at 50 of 56, and corrected 63% of the 27.
- **Untouched lines need the list.** An agent that is only told to look for them finds fewer than half.
- **Line numbers are enough.** They did as well as the paragraphs with the code's diff (+4 points, −8 to 18).
- **One stop for both weakens the half about untouched lines.** A second stop does better and costs 17% more tokens.
- **Commits of notes alone can be skipped.** Their new text had a quarter as many errors per word. A minimum number of new words saves little until it starts to lose errors.

## What 0.8.0 has of it

- **The rule for the new text, for every project** (P54). It begins "When your change edits code and notes". The tested one began "When your change edits notes".
- **The stop with the line numbers, for those who turn it on** (P55), in the words that were tested. With both, a project has the last row of the table.
- **The rule alone, which is the default, wasn't tested in just these words.** The rule in the second row also asks for the untouched lines. So 83% stands for that one, and 80% for the shipped one together with the stop.

## How often it stops

- **By the study's count,** at 279 of the 450 commits in the three projects that edit a gated note.
- **With the code of 0.8.0,** in a replay of 64 commits from five projects that edit a note and change code, 22 stopped, for 1 to 11 lines. All of them passed the second time. The commits are others, and 0.8.0 names only the lines about the function or key that changed, so the two counts can't be compared directly.

## What it doesn't show

- **That any single comparison in run 9 is certain.** None of the seven that were planned is significant once corrected for their number (smallest *p* = 0.12). They rest on 27 and 14 errors. The last row of its table, which is what 0.8.0 has, was added after the first results were seen.
- **Agents that check their own text.** They were told that it was theirs, but hadn't written it.
- **Errors that Opus can't see.** It wrote the notes, found the errors and judged the corrections.
- **Longer sessions,** or ones that were compacted.
- **asbuilt itself.** It wasn't run. The gate's questions and the line numbers were made with the rules of 0.6.1.
- **Other people's projects.** All three are one person's.
