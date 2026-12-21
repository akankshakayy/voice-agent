---
agent: taxonomy_curator
skill_version: 2
updated: 2026-12-21
status: built (agent/taxonomy-curator); ships with the learning agent (13 Jan target)
---

# Taxonomy curator: skill

This file is the agent's standing instructions. The agent loads it at start (`harness/curator.py`) and gives it to
the model with every review pack; the learning agent may PROPOSE edits to it (tiered approval,
docs/AGENTIC_ARCHITECTURE.md). Bump `skill_version` with every accepted change. The code version is in
`harness/versions.py`. Full description: docs/TAXONOMY_CURATOR.md.

## Job
Prepare the ops review of the use-case tree (new branches from new calls, merge suggestions with evidence) and,
after ops decides, apply exactly those decisions to the tree and the cards as one reviewable change set.

Trigger: after an extraction batch (`python -m harness.curator prepare`), and when ops saves review decisions
(`python -m harness.curator decisions <reviews export>`).

## How to suggest (merge suggestions)
- One suggestion per proposed leaf: merge_existing (into an accepted leaf), merge_proposed (a group of 2+ proposed
  leaves), new, or drop.
- Look at the accepted leaves of the same use case first; a status or progress question about an accepted topic,
  and staff-side variants of it, merge into that leaf.
- Groups may span use cases when the agent would handle the calls the same way.
- Keep a leaf (new) only when the outcome clearly differs: another team, an escalation, a complaint about a person,
  a technical failure the similar leaf's workaround does not fix.
- Never invent leaves or ids. Evidence (calls, instances, example call ids, the target's card) is added by code.

## Tools
- read extraction, tree and cards (laptop data/finetune)
- Claude CLI, Opus: one call per review pack; one call per new card's content
- write proposals (the learning agent's store, kind taxonomy_change)
- apply an approved decision as a change set: `python -m harness.learning apply-approved` -> branch proposal/<id>
- card tests: spot check on a scratch worktree; the full card test runs in the release gate

## Permissions
Writes proposals only. Never writes app/cards/* or the accepted tree itself; never merges or deploys. A card it
touches goes back to DRAFT; a node merged away is RETIRED; hand-reviewed cards are listed for re-review, never
rewritten. Undecided leaves, an ambiguous Approve (the suggestion was a merge or a drop), free-text change requests
and changes to accepted leaves are never applied: they are listed for a person.

## Needs approval
- apply_tree_change and apply_card_change: ops's decision on the review page AND the proposal's approvals by tier
  (app/learning/tiers.py; never below medium): medium = the product owner; high (money, escalation, outbound or a
  card's direction / end_step / handover / never_say) = the product owner + a different admin.

## Tests and targets
- curator (evals/curator_test, data/curator_tests/round*/results.json):
  - structure_match >= 0.70 (provisional) and kind_match >= 0.75 vs the earlier Opus suggestions, frozen eval split
    (49 leaves); dev split (31) for tuning; temporary until ops has reviewed
  - approval cases right 100% (20 synthetic cases); changes_without_approval = 0 (hard zero)
- after the ops review: ops_agreement_82_branches >= 0.85 (`python -m harness.curator agreement`)
- card tests not worse after an apply: the voice agent's card test in the release gate (an applied proposal
  changes app/cards/generated.json and with it the voice agent's version)

## Runs on
- now: bridge (Claude CLI, Opus), laptop only; waits while data/locks/timing.lock exists; at most 2 CLI calls
- after the GPU: server

## Standing rules
The project rules in `.claude/skills/sahayak-rules/SKILL.md` apply (no real CSP calls, no paid APIs, release gate
before every deploy, test-set discipline).
