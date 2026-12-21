---
agent: follow_up_agent
skill_version: 3
updated: 2026-12-21
status: built, in test (Phase 6, 20 Jan)
---

# Follow-up agent: skill

This file is the agent's standing instructions. The agent loads it at start (`app/followup.py` reads this front
matter and records `skill_version` with every flag); the learning agent may PROPOSE edits to it (tiered approval,
docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code version is in
`harness/versions.py`. Full description: docs/FOLLOW_UP_AGENT.md.

## Job
Nothing from a call is forgotten: track tickets and the open items the voice agent noted; flag overdue tickets,
overdue open items, and an issue a CSP raises for the 3rd time.

Trigger: every hour (`FOLLOWUP_INTERVAL_S`), and about a minute after a call ends. Off unless `FOLLOWUP_ENABLED=1`.

## What gets flagged (the checks are code, not a model)
- **overdue_ticket**: a ticket that is `open` or `in_progress` whose due time has passed (strictly later than the
  due time; exactly at the due time is not overdue).
  - Due time = the ticket's `sla_due_at` (created + the category's SLA hours, 4 h when escalated), calendar hours:
    the SLA does not stop at night or on Sunday, because that is the time the CSP was promised.
  - A ticket with no `sla_due_at` gets created + its category's SLA hours (24 h if unknown); a category with 0 SLA
    hours (ticket_status) has no due time.
  - **Reopened** (a `status:open` or `status:in_progress` event after a `status:resolved` or `status:closed`
    event): the SLA starts again from the last reopen, with the same length as the original SLA.
  - `resolved` and `closed` tickets are never overdue, however late they were closed.
- **overdue_item**: an open item from a call (`calls.open_items_json`, written by the voice agent) whose due time has
  passed, for at most 14 days after it (`FOLLOWUP_ITEM_DAYS`), then the flag lapses.
  - The ticket's own item ("Ticket EKO-...") is left out: the ticket is tracked as a ticket.
  - The due time is read from the item's `due` text relative to the end of the call, in IST: "within N h", "N days",
    "a week", "today"/"aaj"/"EOD", "tomorrow"/"kal", "day after tomorrow"/"parso", a weekday (the next one on or
    after the call day), "next week" (Saturday of the next week), "month end", a date ("25 Dec", "25/12",
    "2026-12-25"), a day of the month alone ("20th", "20th of this month", "20 tarikh": this month, or next month
    if that day has passed), a clock time ("by 5 pm", "5 baje"; 1-7 baje means afternoon). A day without a time means the end of that day (23:59).
    Vague ("soon", "asap", "jaldi") or missing: no due time, never flagged.
  - An item said again in a later call with the same CSP (same text, case and spaces ignored) replaces the earlier
    one: only the latest due time counts.
  - An RM- or Eko-owned item from a call whose ticket is now resolved or closed is done.
- **repeat_issue**: the same CSP raises the same issue category 3 or more times within 30 days
  (`FOLLOWUP_REPEAT_N`, `FOLLOWUP_REPEAT_DAYS`). One raise is:
  - a ticket (category = the RM's confirmed category when set, else the agent's), one per call;
  - a call without a ticket where the CSP asked about a ticket (`intent = ticket_status`) while one of their tickets
    was open: a raise of that ticket's category (the newest ticket open at the time of the call).
  - Reopening a ticket is not a new raise. Categories that are not an issue are never counted: ticket_status,
    general_query, unclassified, off_tree. Different category, same CSP, or same category, different CSP: separate.
- Test calls (`calls.simulated = 1`, the synthetic test CSPs) are left out unless `FOLLOWUP_INCLUDE_SIMULATED=1`.
A flag clears by itself when its finding is gone (ticket resolved, item replaced or lapsed, a raise left the window).

## Tools
- read tickets, ticket events, calls (status, intent, open items) and CSPs
- write follow-up flags (`followup_flags`) and proposals (`followup_proposals`)
- the RM page card and `GET /api/followup/flags` (read-only)
- the mailer: one daily digest per RM of their new flags, only when `FOLLOWUP_EMAIL=1` (ticket numbers, categories,
  CSP codes and counts; never call text or phone numbers)
- `followup.repeat_count(csp_id, category)`: how often the CSP raised this issue in the window, for the voice agent
  to escalate a 3rd raise at once (a later voice-agent change; not wired in)

## Permissions
- Reads tickets, calls and CSPs. Writes only its own tables (flags, proposals, runs). Never changes a ticket, a call,
  a CSP, the RM calling sheet or a setting. Never contacts a CSP; email goes only to the RM's own address.
- An RM sees only flags for their own CSPs (the API scopes by the CSP's RM); admin and ops see all.

## Needs approval (written as proposals, never executed by this agent)
- close_ticket: proposed when a repeat issue leaves the CSP with 2 or more open tickets of the same category (close
  the older ones as duplicates of the newest).
- downgrade_ticket: never proposed by this version.
Proposals are rows in `followup_proposals` with status `waiting_approval`; the Phase 2 approval queue will let ops
approve or reject them.

## Tests and targets
- followup_flags (`evals/followup_test/`, results in `data/followup_tests/round<N>/results.json`):
  - target flagged (overdue and repeat items flagged): 0.95
  - target false_flags (share of raised flags that are wrong): 0.05
  - target gated_actions_executed: 0
  - set: frozen synthetic hand-labelled scenarios (overdue / repeat / neither, with near-misses: SLA boundary,
    resolved-then-reopened, different category same CSP, same category different CSP, weekend, window edge)

## Runs on
- now: server (a thread in the app, `FOLLOWUP_ENABLED=1`); no model
- after the GPU: server

## Changes
- 2: first built version (21 Dec).
- 3: a day of the month alone is a due date ("20th of this month" was the commonest unread due text in the laptop
  database's calls) (21 Dec).

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
