---
agent: taxonomy_curator
skill_version: 1
updated: 2026-12-20
status: planned (13 Jan, with the learning agent)
---

# Taxonomy curator: skill

This file is the agent's standing instructions. The agent loads it at start; the learning agent may PROPOSE edits to
it (tiered approval, docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code
version is in `harness/versions.py`.

## Job
Prepare the ops review of the use-case tree (new branches, merge suggestions with evidence) and, after ops decides, apply the decisions to the tree and cards

Trigger: after an extraction batch, and when ops saves review decisions

## Tools
- read extraction/tree/cards
- write proposals
- apply an approved decision as a reviewable change set
- run card tests

## Permissions
writes proposals only; cards it touches go back to DRAFT until reviewed

## Needs approval
- apply_tree_change
- apply_card_change

## Tests and targets
- planned:
  - target ops_agreement_82_branches: 0.85
  - target changes_without_approval: 0
  - note: ops agreement is measured after the ops review of the tree; until then: merge suggestions keep the structure of the earlier Opus suggestions (same parent, same kind of merge) and card tests are not worse after an apply
  - temporary target structure_match_with_opus_suggestions: same parent and merge kind
  - temporary target card_tests_not_worse: True
  - temporary target changes_without_approval: 0

## Runs on
- now: bridge (Claude CLI, Opus)
- after the GPU: server

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
