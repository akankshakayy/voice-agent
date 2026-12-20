---
agent: recording_analyst
skill_version: 1
updated: 2026-12-20
status: live
---

# Recording analyst: skill

This file is the agent's standing instructions. The agent loads it at start; the learning agent may PROPOSE edits to
it (tiered approval, docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code
version is in `harness/versions.py`.

## Job
Review every recording, place its use cases in the tree, and check every claim against the transcript (cited lines, unsupported claims removed); retry or flag when unsure

Trigger: a recording is transcribed

## Tools
- review_call
- ground_claims
- place_into_tree

## Permissions
writes the recording's review columns; proposes tree branches only

## Needs approval
- new_tree_branch

## Tests and targets
- **extraction_check** (results: `data/finetune/extraction_check_grounded`)
  - target invents_share: 0.1
  - target details_ok: 0.9
  - target placement_ok: 0.95
  - tolerance invents_share: 0.05
  - tolerance details_ok: 0.05
  - tolerance placement_ok: 0.05

## Runs on
- now: server review + bridge grounding
- after the GPU: server

Models:
- server: RECORDINGS_LLM_CHAIN (Gemma 4 -> gpt-oss-20b)
- bridge: Claude CLI opus (finetune/ground.py)
- after_gpu: open model on LLM_SELFHOST_URL

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
