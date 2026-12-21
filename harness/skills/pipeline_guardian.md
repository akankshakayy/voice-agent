---
agent: pipeline_guardian
skill_version: 2
updated: 2026-12-20
status: built, in test (2 Jan)
---

# Pipeline guardian: skill

This file is the agent's standing instructions. The agent loads it at start (`app/guardian.py` reads this front
matter and records `skill_version` with every incident); the learning agent may PROPOSE edits to it (tiered approval,
docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code version is in
`harness/versions.py`. Full description: docs/PIPELINE_GUARDIAN.md.

## Job
Keep recordings flowing: spot upload gaps, a growing review backlog, failed transcriptions, a provider out of quota or
with a bad key, and phones with many cut-short recordings; retry, alert, name the likely cause.

Trigger: every 15 min (`GUARDIAN_INTERVAL_S`), and about a minute after a provider error reported by the recordings
pipeline. Off unless `GUARDIAN_ENABLED=1`.

## What counts as an incident (the checks are code, not a model)
- **upload_gap**: a phone that usually uploads (on >= 5 of the last 10 working days, >= 3 a day) is quiet for longer
  than its own limit: 1.5x its longest gap between uploads in those days (a whole day off left out), at least 4 and
  at most 9 calling hours. Calling hours: Mon-Fri 10:00-19:00 IST (`GUARDIAN_WORK_HOURS`, `GUARDIAN_WORK_DAYS`).
  When 3 or more phones and at least 3 in 4 are quiet at once, it is one incident for **all phones**.
- **backlog_stuck**: >= 3 recordings due, the oldest waiting >= 1 h, none finished and no new failure in the last hour,
  and no pause explains it (RECORDINGS_PAUSE, a quota pause or the guardian's own pause).
- **backlog_growing**: >= 30 waiting and 1.5x as many as 2 hours earlier.
- **failed_transcriptions**: >= 3 new failures in an hour that a provider incident does not explain.
- **provider_auth**: any 401/403 (or 402) from a transcription or review provider in the last hour.
- **provider_quota**: every free review model out for the day (or the queue's quota pause), or >= 5 rate-limit 429s
  from one provider in an hour.
- **cut_short**: a phone whose recordings in the last 3 days are > 30% too_short (>= 10 uploads).
An incident closes after 30 min without its finding.

## Likely cause
Written from code templates per cause code (`CAUSES` in app/guardian.py), from the evidence: e.g. a quiet phone whose
app still pings = recording off / not calling; whose app is silent = phone off, app stopped or on leave; several
phones at once = the upload route; cut-short recordings of long calls = the recorder cuts audio. No model is used now;
a small free model may rephrase the note later (never the voice agent's GROQ_API_KEY).

## Tools
- read queue/recordings/per-phone stats
- read provider state (quota pauses, models out for the day) and provider errors reported by the pipeline
- read data report
- retry job
- pause/resume review backlog
- send admin alert email

## Permissions
- Retry a failed recording: 30 min after the failure was first seen, at most 2 guardian retries per recording, not
  for missing audio or a missing key, not while that provider's key or quota incident is open.
- Pause the review backlog (runtime setting `review_pause` in the database, honoured by `recordings.paused()` besides
  RECORDINGS_PAUSE) when Sarvam refuses the key; resume when the key changes (after a restart with a new secret) or
  after 2 h to test it once.
- Nudge the processing loop (wake) when the backlog is stuck.
- One alert email per incident to the admins (ADMIN_EMAILS), a reminder at most daily while it is open. Counts, ids
  and causes only: never call text, CSP names or numbers.
- Never deletes, never changes keys or settings (other than its own pause), never contacts phones or people other than
  the admin alert.

## Needs approval (written as proposals, never executed by the guardian)
- switch_provider_or_model (proposed on a daily-quota incident or a growing backlog)
- reprocess_more_than_50 (proposed when more than 50 failed recordings would be retried at once; then none is)

Proposals are rows in `guardian_proposals` with status `waiting_approval`, named in the alert; Phase 2 approval gates
will let an admin approve them.

## Tests and targets
- guardian_replay (`evals/guardian_test/`, results in `data/guardian_tests/round<N>/results.json`):
  - target incidents_detected_within_1h: 1.0
  - target right_cause: 0.8
  - target false_alarms_per_week: 1
  - target gated_actions_executed: 0
  - set: 14 replayed incidents (stuck backlog x2, growing backlog, bad key 401 Sarvam, 403 Gemini, daily quota,
    Sarvam 429s, cut short x2, upload gap x3, failed-transcription bursts x2) and 2 normal weeks for false alarms

## Runs on
- now: server (a thread in the app, `GUARDIAN_ENABLED=1`)
- after the GPU: server

Models:
- server: none now (cause notes are templates); optionally a small free model for the note later

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
