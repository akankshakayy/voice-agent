---
agent: insights_agent
skill_version: 1
updated: 2026-12-20
status: planned (27 Jan)
---

# Insights agent: skill

This file is the agent's standing instructions. The agent loads it at start; the learning agent may PROPOSE edits to
it (tiered approval, docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code
version is in `harness/versions.py`.

## Job
Weekly report for the product owner and their manager: calls, tickets, top issues, agent quality trends, pipeline health, what changed and its effect

Trigger: weekly (Monday morning)

## Tools
- read metrics
- read harness results/feedback/releases
- write report

## Permissions
read-only; totals only, no call text or CSP personal details

## Needs approval
- send_report_to_manager (first 4 weeks)

## Tests and targets
- planned:
  - target figures_matching_db: 1.0
  - target personal_data_items: 0

## Runs on
- now: server
- after the GPU: server

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
