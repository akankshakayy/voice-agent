---
agent: learning_agent
skill_version: 1
updated: 2026-12-20
status: planned (Phase 5, 13 Jan)
---

# Learning agent: skill

This file is the agent's standing instructions. The agent loads it at start; the learning agent may PROPOSE edits to
it (tiered approval, docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code
version is in `harness/versions.py`.

## Job
New calls -> extraction -> tree placement -> proposed nodes for ops -> regenerated cards -> test rounds -> a PROPOSED card/playbook update, live only after approval

Trigger: weekly or N new transcribed calls

## Tools
- none

## Permissions
writes proposals only

## Needs approval
- card_change
- playbook_change

## Tests and targets
- none yet

## Runs on
- now: bridge
- after the GPU: server

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
