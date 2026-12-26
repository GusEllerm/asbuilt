---
type: results
status: active
authority: log
summary: "Agents audited notes for statements that are wrong. 36 notes that were gated and up to date had 5.0 real faults each, against 4.5 in a project without a gate. A packet of claims and code didn't help, a second audit did, and neither the age of claims nor the number of acks pointed at the faults."
created: 2026-12-25
updated: 2026-12-25
reviewed: 2026-12-25
tags: [live-docs, results, audit]
---

# Note Audits 2026-12

> **Provenance:** two experiments (trail runs 5 and 6) by a research session of the user, outside this repository, on 2026-12-25. This is a summary of its reports. The raw data isn't here. Why D61 and D63 are as they are.

## Setup

An agent got one note, the repository to search, and the task to find statements that are wrong today. Two agents of a stronger model then checked every reported fault against the code, and a third settled what they disagreed on.

| | Run 5 | Run 6 |
|---|---|---|
| Notes | 20 of hpc-bridge, which has no gate | 42 in three gated projects, 36 of them up to date with the code they name |
| Audits | 120: three ways, two of each per note | 84: two per note |
| Reports that were real | 133 of 139 (without a packet) | 346 of 355 |

## What was found

| Two audits per note, without a packet | No gate (20 notes) | Gated and up to date (36 notes) |
|---|---|---|
| Different real faults per note | 4.5 (3.4 to 5.8) | 5.0 (4.1 to 5.9) |
| Per 1,000 words | 2.1 (1.6 to 2.6) | 2.2 (1.7 to 2.7) |
| Serious ones per note | 1.3 (0.8 to 1.8) | 1.9 (1.3 to 2.6) |

- **A second audit helps:** in run 5 one audit found 3.3 faults, and two found 4.5 between them.
- **A packet doesn't, clearly:** +0.23 faults (−0.08 to +0.53) for 16% more words. With claims chosen by age it found as many as with claims drawn at random (P52).
- **The age of claims hardly points at faults (P50).** In the gated projects the odds were 1.2 times higher (0.8 to 1.9) where the code had changed since. 134 of the 179 faults were in other places. The length of a claim ranked them better.
- **Nor do acks.** Notes with five acks or more had 1.24 times the faults per word (0.81 to 1.95, *p* = 0.34), and 0.94 times the serious ones. Only ten notes had that many, so a modest effect isn't ruled out.

## What it doesn't show

- **That the gate does nothing.** Faults that it prevented never reach an audit, and there is no copy of these projects without it.
- **Other people's projects.** All four are one person's, and one model did the audits.
- **The instructions in the guide word for word.** The agents had the same text about what is a fault and what to record, but they searched with a logged tool and had 40 look-ups.

## A lead for later

Seen after the results, so it needs a test of its own. 69 of the 179 faults (39%) are proven by code that the note is bound to and that changed after the claim was written: the gate could ask, and the claim stayed. Acks often come in batches: of 719 by hand on the 42 notes, 445 were given in the same words to another note within two minutes. A gate that shows each claim beside the changed code might catch more. **A proposal of the research session, not decided.**
