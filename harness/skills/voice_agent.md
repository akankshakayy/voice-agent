---
agent: voice_agent
skill_version: 1
updated: 2026-12-20
status: live
---

# Voice agent: skill

This file is the agent's standing instructions. The agent loads it at start; the learning agent may PROPOSE edits to
it (tiered approval, docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code
version is in `harness/versions.py`.

## Job
Handle a CSP call like a good RM: right use case, the card's details one question at a time, the right end step, no promises or invented figures

Trigger: a call (browser console; Knowlarity line behind its switch)

## Tools
- create_ticket
- escalate
- resolved_by_agent
- end_call
- call_notes

## Permissions
writes calls, tickets and open items of the calling CSP only

## Needs approval
- close_ticket
- downgrade_ticket
- settlement_account_change
- outbound_call_list

Never delayed by an approval:
- escalate

## Tests and targets
- **cards** (results: `data/cards_tests/round*/scored.json`)
  - target use_case_right: 1.0
  - target details: 0.9
  - target reasks: 0
  - target two_question_turns: 0
  - target end_step_right: 0.9
  - target rule_breaks: 0
  - target judge_mean: 4.0
  - target judge_below_3: 0
  - target median_turn_s: 2.5
  - tolerance use_case_right: 0.03
  - tolerance details: 0.03
  - tolerance reasks: 2
  - tolerance two_question_turns: 2
  - tolerance end_step_right: 0.03
  - tolerance rule_breaks: 0
  - tolerance judge_mean: 0.1
  - tolerance judge_below_3: 3
  - tolerance median_turn_s: 0.5
- **inbound_recognition** (results: `data/cards_tests/round*/inbound.json`)
  - target right_by_turn2: 0.9
  - tolerance right_by_turn2: 0.03

## Runs on
- now: server
- after the GPU: server

Models:
- server: Groq chain (AGENT_GROQ_MODEL) / Gemma 4 / Rules fallback
- bridge: Claude CLI haiku (testing only)
- after_gpu: open model on LLM_SELFHOST_URL

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
