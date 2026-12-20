---
agent: quality_agent
skill_version: 1
updated: 2026-12-20
status: gate built (Phase 1); nightly + drift planned (Phase 4)
---

# Quality agent: skill

This file is the agent's standing instructions. The agent loads it at start; the learning agent may PROPOSE edits to
it (tiered approval, docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code
version is in `harness/versions.py`.

## Job
Keep every agent at or above its targets: test runs on every change and nightly, behaviour drift, email alerts, release gate

Trigger: before every deploy (harness.gate) and nightly

## Tools
- none

## Permissions
read-only on live data; can block a release; sends alerts

## Needs approval
- none

## Tests and targets
- none yet

## Runs on
- now: bridge
- after the GPU: server

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
