---
agent: follow_up_agent
skill_version: 1
updated: 2026-12-20
status: planned (Phase 6, 20 Jan)
---

# Follow-up agent: skill

This file is the agent's standing instructions. The agent loads it at start; the learning agent may PROPOSE edits to
it (tiered approval, docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code
version is in `harness/versions.py`.

## Job
Track open items and tickets from calls; flag overdue items and issues raised a 3rd time

Trigger: hourly and when a call ends

## Tools
- none

## Permissions
reads tickets and calls; writes flags; closing or downgrading a ticket is gated

## Needs approval
- close_ticket
- downgrade_ticket

## Tests and targets
- none yet

## Runs on
- now: server
- after the GPU: server

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
