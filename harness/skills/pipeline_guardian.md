---
agent: pipeline_guardian
skill_version: 1
updated: 2026-12-20
status: planned (2 Jan)
---

# Pipeline guardian: skill

This file is the agent's standing instructions. The agent loads it at start; the learning agent may PROPOSE edits to
it (tiered approval, docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code
version is in `harness/versions.py`.

## Job
Keep recordings flowing: spot upload gaps, a growing review backlog, failed transcriptions, a provider out of quota or with a bad key, and phones with many cut-short recordings; retry, alert, name the likely cause

Trigger: every 15 min and on any provider error

## Tools
- read queue/recordings/per-phone stats
- read provider quota headers
- read data report
- retry job
- pause/resume review backlog
- send admin alert email

## Permissions
retries (max 2 per recording) and pause/resume only; never deletes, changes keys or settings, or contacts phones or people other than the admin alert

## Needs approval
- switch_provider_or_model
- reprocess_more_than_50

## Tests and targets
- planned:
  - target incidents_detected_within_1h: 1.0
  - target right_cause: 0.8
  - target false_alarms_per_week: 1
  - set: replayed incidents: stuck backlog, bad key 401, quota 429, phone with >30% cut-short, upload gap; normal-day replay for false alarms

## Runs on
- now: server
- after the GPU: server

Models:
- server: small model for the cause note only; the checks are code

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
