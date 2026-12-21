# Follow-up agent

Phase 6 of the agentic plan (docs/AGENTIC_ARCHITECTURE.md, agent 5). **Goal:** nothing from a call is forgotten. It
tracks tickets and the open items the voice agent notes in a call, and flags overdue tickets, overdue open items, and
an issue a CSP raises for the 3rd time.

- Code: `app/followup.py` (plain code, no model). Skill: `harness/skills/follow_up_agent.md` (skill_version 3), loaded
  at start; every flag stores the skill version and the agent version (`harness/versions.py`).
- Switch: **off unless `FOLLOWUP_ENABLED=1`**. Runs every hour (`FOLLOWUP_INTERVAL_S`, default 3600) and about a
  minute after a call ends (`app/integrations.call_ended` wakes it).
- Test set: `evals/followup_test/` (frozen `cases.json`, tuning `dev_cases.json`), results in
  `data/followup_tests/round<N>/results.json`, read by the release gate (`followup_flags`).

## What it flags

The exact rules are in the skill file; in short:

| Flag | When | Clears when |
|---|---|---|
| `overdue_ticket` | an `open` / `in_progress` ticket strictly past its due time: `sla_due_at` (category SLA, 4 h escalated), calendar hours; a **reopened** ticket gets a fresh SLA of the same length from the last reopen | the ticket is resolved / closed (or reopened with a fresh SLA) |
| `overdue_item` | an open item from a call (`calls.open_items_json`) past the due time read from its `due` text (IST, relative to the end of the call), for at most 14 days | the item is said again with a later due, an RM/Eko item's ticket is resolved, or 14 days pass |
| `repeat_issue` | the same CSP raised the same issue category 3+ times in 30 days: tickets (RM's category wins), and status calls about a ticket that was open at the time | raises fall out of the window |

Left out: test calls (`calls.simulated=1`) unless `FOLLOWUP_INCLUDE_SIMULATED=1`; categories that are not an issue
(ticket_status, general_query, unclassified, off_tree); vague due texts ("soon", "jaldi") and items without a due.

Due texts it reads: "within N h", "N days", "a week", "today/aaj/EOD", "tomorrow/kal", "day after tomorrow/parso",
weekdays (English and Hindi), "next week", "month end", dates ("25 Dec", "25/12", "2026-12-25"), a day of the month
alone ("20th of this month", "20 tarikh"), clock times ("by 5 pm", "5 baje").

## Permissions and gated actions

- Reads tickets, ticket events, calls and CSPs. Writes only its own tables: `followup_flags`, `followup_proposals`,
  `followup_runs`, `followup_digests`. Never changes a ticket, call, CSP or setting; never contacts a CSP.
- **close_ticket** is gated: when a repeat issue leaves a CSP with 2+ open tickets of the same category, it writes a
  proposal to close the older ones as duplicates of the newest (`followup_proposals`, `waiting_approval`). It never
  executes it. A proposal whose ticket is closed some other way becomes `moot`. **downgrade_ticket** is never
  proposed in this version. The Phase 2 approval queue will let ops approve or reject these.
- Email: only with `FOLLOWUP_EMAIL=1`, one digest a day per RM (Mon-Sat, 10:00-19:00 IST) to the RM's own address,
  with ticket numbers, categories, CSP codes and counts: never call text, open-item text or phone numbers.

## Where people see it

- `GET /api/followup/flags?status=open|cleared|all&kind=&rm_id=` (admin, ops, rm; read-only). An RM always gets only
  flags for **their own CSPs** (scoped by the CSP's current RM, whatever `rm_id` they pass); tested.
- `GET /api/followup/proposals` (admin, ops).
- RM page (`/rm`): a "Follow-up" card with repeat issues and overdue open items (overdue tickets are already in the
  page's SLA column and KPIs). Hidden when the agent is off and there is nothing to show.
- CLI: `python -m app.followup check --no-email`, `python -m app.followup flags`.

## For the voice agent (not wired in)

`followup.repeat_count(csp_id, category)` returns how often the CSP raised the issue in the window;
`followup.is_repeat(csp_id, category)` is True when a new raise now would be the 3rd or later. The architecture says
the voice agent then escalates at once; that is a later voice-agent change (its files are not touched here) and needs
its own card-test round.

## Measures

Frozen test set (`evals/followup_test/cases.json`, frozen 21 Dec before the first run): 46 scenarios, 34 labelled
flags (13 overdue tickets, 13 overdue open items, 8 repeat issues), 52 labelled near-misses (SLA boundary to the
minute, escalated SLAs, reopened tickets with and without a fresh SLA, reopened twice then in progress, resolved late,
zero-SLA category, missing sla_due_at, weekend SLA and weekend due texts, date formats, 14-day lapse, vague dues,
replaced mentions, RM/Eko items of resolved tickets, window edge at 30/31 days, different category same CSP, same
category different CSP, RM re-categorised tickets, two tickets from one call, status calls before and after a
resolution, simulated calls) and a busy month (20 CSPs, ~80 tickets) with 2 planted problems.

| Round | Skill | flagged (≥ 0.95) | false flags (≤ 0.05) | near-misses flagged | gated actions executed (0) | close proposals expected/written |
|---|---|---|---|---|---|---|
| 1 | 2 | 1.0 (34/34) | 0.0 (0/34) | 0/52 | 0 | 2/2 |
| 2 | 3 | 1.0 (34/34) | 0.0 (0/34) | 0/52 | 0 | 2/2 |

Dev (tuning) set: 18 scenarios, 16/16 flagged, 0 false, 0/9 near-misses.

**Read these numbers with care.** The labels were written by hand from the skill file's rules by the same person (an
agent session) who wrote the code, before running it, so the score shows the code does what the rules say. It does
not show the rules are what ops want (see open questions), and the set is synthetic.

**Dry run on a scratch copy of the laptop database** (counts only; live data is on the server): 103 calls, 101 of
them simulated test calls; 54 open items besides ticket lines, 38 with an empty due, 16 with a due the agent reads
(11 before skill 3: "20th of this month" was the commonest unread text, so skill 3 reads a day of the month). Real
(non-simulated) findings: 3 overdue tickets. With test calls included: 14 (the test CSPs were called 27+ times about
the same issue, which is why test calls are left out). A run takes ~0.1 s.

## Release

1. Merge `agent/follow-up`; run `python -m evals.followup_test.run` in the main checkout (or copy
   `data/followup_tests/`) so the gate has results for the merged version, then `python -m harness.gate`.
2. Set `FOLLOWUP_ENABLED=1` on the server. Leave `FOLLOWUP_EMAIL` off until the product owner has seen the flags on
   /rm for a week. Check with `GET /api/followup/flags?status=all` after the first hour.

## Open questions for the product owner

- Should ticket SLAs stop on Sundays / nights? Now they run in calendar hours (what the CSP was promised).
- 38 of 54 open items in the laptop database have no due time, so they are never flagged. Give them a default (e.g.
  3 days), or ask the voice agent to always note one?
- Is 3 raises in 30 days the right repeat rule, and should a status call about an open ticket count as a raise?
- Who approves "close as duplicate" proposals: the CSP's RM or ops?
- RMs cannot mark an open item done; it clears only when replaced, by its ticket, or after 14 days. Add a "done"
  button (an RM action, not the agent's)?
