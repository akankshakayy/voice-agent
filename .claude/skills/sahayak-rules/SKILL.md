---
name: sahayak-rules
description: Standing rules for any work on Eko Sahayak (voice agent, recordings, harness, agents). Read before changing code, running tests or evals, deploying, or touching data or the laptop's disk.
---

# Sahayak standing rules

## Never
- **Call a real CSP**, in any form: no dialling, outbound attempts, SMS, or a real CSP number as a test caller ID.
  `REAL_CSP_CALLS` stays off. The RM calling sheet is read-only reference data: never edit it or use it in tests.
- **Use a paid API** without the owner's OK. Free tiers and open-source models come first: Groq free, Gemini free,
  Sarvam, and self-hosted models after the GPU.
- **Put the Claude CLI on the server or in the product.** It is for laptop scripts, evals and the bridge only
  (subscription terms).
- **Force-push or rewrite shared history.** Ask before any rewrite. Batch jobs never commit.
- **Deploy without the release gate.** Run `python -m harness.gate` before every `eko-deploy deploy`. Ship only
  pushed commits; the server builds from `~/voice_agent` after `git pull`. Record the live versions afterwards with
  `python -m harness.gate --mark-deployed rNNNN`.
- **Touch the owner's laptop disk outside this repo and the scratchpad** (Downloads, other folders, deleting or
  moving files) without asking. The task tracker is the exception (below).
- **Broad `pkill`.** Stop only your own processes, by PID or exact pattern.

## Always
- **WIP on branches.** Merge to `main` only after the tests pass; the live line may be a hotfix branch (check
  memory `eko-deploy-facts`).
- **Push after each round**, with that round's numbers in the commit message (per use case / per agent).
- **Update the task tracker** (`~/Downloads/Task_Tracker_Eko_Sahayak.xlsx`) every working session.
- **Get evidence before a fix**: the real traceback or a failing test, and proof of which code is live.
- **Live data is on the server.** Judge live recordings from `eko-deploy logs`, never from the laptop database.
- **Write a doc for each major feature** in `docs/`, then commit and push it.

## Test-set discipline
- Frozen test sets are never edited to make a run pass. A case whose premise changed gets a note and a new id.
- Held-out sets are never tuned on. Report only their totals.
- Fixes come from the TRAIN split or general rules, not from copying test cases.
- Timing tests (turn time) run with no other Claude CLI job going (lock `data/locks/timing.lock`). Results from
  a shared account are labelled as such.
- Every result carries the agent's version (`harness/versions.py`). The gate trusts only results for the exact
  version being released.
