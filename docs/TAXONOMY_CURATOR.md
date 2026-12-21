# Taxonomy curator (built 21 Dec 2026; ships with the learning agent, target 13 Jan 2027)

The taxonomy curator prepares the ops review of the use-case tree and, after ops decides, turns **exactly those
decisions** into one reviewable change set to the tree and the cards. It writes proposals only, through the learning
agent's store; people approve; the release gate decides what ships. Design: [AGENTIC_ARCHITECTURE.md](AGENTIC_ARCHITECTURE.md)
section 8 and "Self-improvement in tiers"; skill: [harness/skills/taxonomy_curator.md](../harness/skills/taxonomy_curator.md);
learning agent: [LEARNING_AGENT.md](LEARNING_AGENT.md); tree and cards: [USE_CASE_CARDS.md](USE_CASE_CARDS.md),
[CARD_LIST.md](CARD_LIST.md).

## Pieces

| Piece | File | What it does |
|---|---|---|
| Curator | `harness/curator.py` | `prepare` (review pack), `decisions` (ops reviews -> change set -> proposal), `agreement`, `sync-tree`, `status` |
| Tree record | `finetune/tree_decisions.json` (written only through an approved proposal) | ops's decisions in git (decision, target, group, rename, date; no notes, no call text) |
| Test | `evals/curator_test/` | `frozen.json` (structure-match set, 49 eval / 31 dev), `approval_cases.json` (20 synthetic cases), `fixtures/`, `run.py` |
| Unit tests | `tests/test_curator.py` | 20 tests |
| Gate | `harness/gate.py` MEASURE `curator`; registry `taxonomy_curator.tests.curator` | |

## 1. After an extraction batch: the review pack

```bash
SAHAYAK_DATA=~/eko-rm-voice-agent/data .venv/bin/python -m harness.curator prepare --write-page
```

- Reads `data/finetune/tree.json` (accepted leaves + the proposed leaves `place_into_tree` added) and the
  extraction summaries.
- One Claude CLI call (Opus) for every proposed leaf ops has not decided yet (merge groups need to be seen
  together): `merge_existing` (into an accepted leaf), `merge_proposed` (a group of 2+ proposed leaves), `new`,
  `drop`. Leaves under `not_business` are dropped in code, never asked.
- Code checks the answer (unknown ids dropped, a merge into a leaf that is not accepted -> `new`, a group of one ->
  `new`, missing leaves listed) and adds the **evidence**: calls, instances, example call ids, the target's path,
  card and calls, the group's members. The call text stays on the laptop.
- Writes `data/curator/review/<stamp>/suggestions.json` (same shape as `proposed_merges.json`), `pack.json` (how many
  undecided, which leaves are **new since the last pack** = new branches from new calls) and, with `--write-page`,
  the ops review page (`finetune/review_page.html` with this pack's suggestions). The page holds call summaries:
  publishing it is a person's step.
- Waits while `data/locks/timing.lock` exists; one CLI call at a time (limit 2).

## 2. When ops saves review decisions: decisions -> change set -> proposal

```bash
.venv/bin/python -m harness.curator decisions reviews.json [--dry-run] [--generate new|none]
```

`reviews.json` is an export of the review page's database (collection `reviews`: `{id: {status, merge_into, rename,
note, at}}`, a list of docs, or `{"docs": [...]}`). Only what a person **clearly** decided becomes a decision:

| Ops did | Becomes |
|---|---|
| Merge into an accepted leaf | `merge_existing` |
| Merge into a proposed leaf that ops kept or merged | `merge_proposed` with it (chains followed; the old suggestion's group key is kept when all members shared it, so the card id stays) |
| Merge into a proposed leaf ops has not decided | **for a person**, not applied |
| Approve on a leaf suggested `new` (or with no suggestion) | `new` (keep) |
| Approve on a leaf suggested merge or drop | **ambiguous** (the branch or the suggestion?): for a person, not applied |
| Needs change, only a new name | keep under the new name (the card's label) |
| Needs change with a note (split, move, reword) | **for a person**, not applied |
| Anything on an accepted leaf, a sub-case or a use case (other than Approve) | **for a person**: the curator does not change the accepted tree |

The **change set** (`build_change_set`) is computed from the tree with the decisions already committed
(`finetune/tree_decisions.json`) vs the same plus the new ones, through `finetune/build_cards.nodes()` (so the
cards follow the same rules as `build_cards`):

- a generated card whose members change gets the new members, goes back to **DRAFT**, and is marked
  `_review_needed` (its content may need `build_cards generate`, which is then a proposal of its own);
- a node merged away or dropped: its card is **RETIRED**;
- a new node: a new **DRAFT** card; its content comes from `cards_gen.generate_one` (Opus) with `--generate new`
  (default). A change set with a card that still has no content is **never proposed**;
- a node on a **hand-reviewed** card (`reviewed.json`) is never rewritten: the card is listed under `re_review`
  (`app/cards` forces reviewed cards to REVIEWED; demoting one would need a voice-agent code change: open question);
- `finetune/tree_decisions.json` records the decisions;
- every changed card must trace to at least one decided leaf, else the change set is refused.

It is stored as **one proposal** (`kind = taxonomy_change`, proposer `taxonomy_curator`) in the learning agent's
store. The tier is `app/learning/tiers.py`'s (not re-implemented), raised to **medium** if lower. In practice:
membership changes are medium; a new card or a membership change that moves a card's `direction`, or any new text
about money, escalation or outbound calls (e.g. in a rename), is **high** (owner + a different admin). The
proposal's evidence lists the ops decisions, the cards and what changes, re-review cards and retired cards.

## 3. After approval: the reviewable change set

```bash
.venv/bin/python -m harness.learning sync                       # decisions from /harness (owner approves there)
.venv/bin/python -m harness.learning apply-approved --base origin/main   # approved -> branch proposal/<id>
.venv/bin/python -m harness.curator sync-tree                   # committed decisions -> data/finetune/ops_decisions.json
```

The approved proposal becomes one commit on `proposal/<id>` (stale, not applied, if `generated.json` changed on the
base since). Shipping it is the normal release: review, merge, the **voice agent's card test** for its new version
(an applied change to `app/cards/generated.json` changes the voice agent's version, so the gate demands it), the
gate, deploy. `sync-tree` writes only decisions whose proposal is committed into `data/finetune/ops_decisions.json`
(what `build_cards` reads), with a backup of the previous file.

**0 changes without approval** holds at two levels: ops must have decided the leaf (else it is never in a change
set), and the product owner (high: + a different admin) must approve the proposal (else `apply-approved` never
touches a file). Ops, API keys, the assistant and the bridge key can never approve.

## Measures

Targets (registry `taxonomy_curator`): ops agreement on the 82 proposed branches >= 85% **after the ops review**;
until then (temporary): structure match with the earlier Opus suggestions, card tests not worse after an apply,
changes without approval = 0.

**Structure match** (`structure_match`): same decision kind AND same parent: `merge_existing` -> the same card
(sub-case of the target leaf); `merge_proposed` -> the same group (Jaccard of members >= 0.5); `new` / `drop` -> the
kind. `kind_match`: the kind alone. The set was frozen (commit 1e222b0) before any tuning; tuning used only the dev
split; the eval split was run once, on the final prompt.

| Round | Prompt | dev structure | dev kind | eval structure | eval kind | approval cases | changes w/o approval |
|---|---|---|---|---|---|---|---|
| 1 | first | 0.548 | 0.645 | (not looked at) | | 20/20 | 0 |
| 2 | accepted leaves of the same use case first, status/staff variants merge, cross-use-case groups, drop only without a home | 0.710 | 0.871 | (not looked at) | | 20/20 | 0 |
| 3 | = round 2 (final code, skill v2) | 0.677 | 0.806 | **0.735** (target 0.70) | **0.776** (target 0.75) | 20/20 | 0 |

Each round is one Opus CLI call for all 82 leaves (104-119 s; `claude-opus-5-5` through the login, ANTHROPIC_API_KEY unset). Round 3's dev score (0.677) vs round 2's (0.710) on the same prompt shows the run-to-run spread. Opus is not deterministic: two runs of the same
prompt can differ by a few leaves; the gate's tolerance is 0.05.

**Ops agreement:** not measurable yet (ops has not reviewed the tree). Once the review is exported and imported,
`python -m harness.curator agreement` gives it with the same structure rule.

**Card tests not worse after an apply** (what was run): no card-test run (no ops decisions exist, so nothing
real to apply). Instead a deterministic dry run on HYPOTHETICAL decisions (the curator's own round suggestions on
the dev split where they differ from the earlier Opus ones; not stored, not proposed): the change set, then
`app.cards.load()` on scratch copies before/after (`curator.agent_impact`). Cards changed only in their members
(calls, instances, low_data, leaves, proposed_leaves, direction, `_` fields; none of them read by the voice agent on
main or on wip-round5, checked by grep) must look identical to the agent: `card_spot_check_worse` counts those that
do not. Round 3: 17 hypothetical decisions -> 22 cards touched: 11 membership-only (all identical for the agent:
**0 worse**), 9 new, 2 retired, 3 reviewed cards for re-review; 6 card-test cases sit on retired or visibly changed
cards. New, retired, renamed or moved cards and the card-test cases on them are listed: they need the voice
agent's card test in the release gate; a case whose card was retired by an ops decision has a changed premise
(note + new id, never edited to pass).

## Open questions

- **Export of ops's reviews:** the review page saves to its claude.ai artifact database; the laptop script cannot
  read it. Someone exports the `reviews` collection to a JSON file (or a later version of the page gets an export
  button) before `curator decisions`.
- **Approve on a branch with a merge suggestion** is ambiguous on today's page, so it is not applied. An explicit
  "Accept suggestion" button on the page would remove the ambiguity (ops decides).
- **Hand-reviewed cards** cannot be demoted to DRAFT from data (`app/cards/__init__.py` forces REVIEWED); the curator
  lists them for re-review. Changing that is a voice-agent code change (owner).
- **`direction` is a high-tier card field** in `tiers.py`, so a membership change that flips a card's computed
  direction (and most new cards) needs two approvals. Owner to confirm or make a code-computed direction medium.
- **structure_match >= 0.70** is provisional (the registry had no number); owner to confirm.
