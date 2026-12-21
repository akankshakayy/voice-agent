# Agentic architecture for Eko Sahayak (design approved 18 Dec 2026, with changes)

Nine agents share one harness (five from 18 Dec, the Sahayak assistant, and four added 20 Dec: pipeline guardian,
taxonomy curator, insights agent, outbound planner). Deterministic plumbing (upload, transcription, deliveries to
Prachi and AutoGMap, ticket creation, sending an alert) stays plain code, not agents. Every agent has a goal, a trigger, tools, permissions, what needs a person's
approval (maker-checker), a test set with targets, traces, versioning and rollback. Today's state of every LLM use
is in [AGENT_INVENTORY.md](AGENT_INVENTORY.md).

## Where things run: now, and after the GPU

| | Now (no GPU) | After a 48 GB GPU ([GPU_REQUEST.md](GPU_REQUEST.md)) |
|---|---|---|
| Live voice agent | server: Groq chain / Gemma 4 / Rules fallback (code controls the call) | server: open model on the GPU |
| Recording analyst | server: Gemma 4 → gpt-oss-20b review; grounding check runs on the bridge | server: review + grounding on the GPU |
| Learning, quality agents | **development bridge**: laptop schedule with the Claude CLI, results submitted to the server | server, scheduled, on the GPU |
| Follow-up agent | server (mostly code, LLM optional) | server |

**The bridge is temporary.** The laptop schedule with the Claude CLI exists only for development until the GPU
arrives. It runs on the developer's personal Claude plan, which Anthropic's terms do not allow for a product, so the
production design never depends on it: every agent has a server runtime, and when the bridge is off, nothing live
breaks (bridge jobs only make proposals and test results).

**One setting per agent:** `AGENT_RUNTIME_<AGENT>=bridge|server` (default from `AGENT_RUNTIME`), with the server
model in `LLM_SELFHOST_URL` / the agent's model setting. Switching an agent to `server` after the GPU is a setting
change plus a passed release gate on that agent's test set, no code change.

**Bridge → server sync key.** The bridge talks to the server with its own narrow key (`HARNESS_SUBMIT_KEY`), not the
read-only analysis key and never an admin login. It can only submit proposals (card/playbook changes, tree
proposals) and test results; it cannot change live data, tickets, cards or settings. Every submission is logged
(who, what, when, hash), and the key can be revoked on /admin at once.

## The agents

### 1. Voice agent (exists)
- **Goal:** handle a CSP call like a good RM: right use case, the card's details one question at a time, the right
  end step, never a promise or invented figure.
- **Trigger:** a call (browser console; Knowlarity phone line behind its switch).
- **Tools:** create ticket, escalate (hand over to a person), resolve from the ticket's stored status, end call,
  call notes.
- **Permissions:** writes calls, tickets, open items of the calling CSP only.
- **Approval (maker-checker):** **never on escalation or hand-over to a person**: those happen at once (anger,
  fraud, a person asked). Raising a ticket happens at once too (it is the CSP's record). Gated, because they can
  wait: closing or downgrading a ticket, a settlement-account change, any outbound call list. These go to the
  approvals queue (`app/approval_gates.py`, wired in Phase 2) and wait for ops.
- **Test set + targets:** card tests (108 frozen cases, 48 use cases: use case 100%, details ≥ 90%, re-asks 0,
  two-question turns 0, end step ≥ 90%, rule breaks 0, judge ≥ 4.0 with none below 3, median turn ≤ 2.5 s);
  inbound recognition (106 cases: right card by turn 2 ≥ 90%).

### 2. Recording analyst
- **Goal:** for every uploaded recording: review, use-case placement in the tree, and a self-check against the
  transcript: every claim cites lines, unsupported claims removed; when unsure, retry once, then flag for a person.
- **Builds on** the grounding already done for the 491 calls (`finetune/ground.py`: claims with line citations, a
  separate verifier pass); no second implementation.
- **Trigger:** a recording is transcribed.
- **Tools:** review model, grounding check, tree placement (proposals for new branches only).
- **Permissions:** writes the recording's review columns; proposes tree branches (never edits the reviewed tree).
- **Approval:** new tree branches → ops review page (exists).
- **Test set + targets:** the 20-call extraction check: invented claims under 10% of use cases, details ≥ 90%,
  placement ≥ 95%.

### 3. Learning agent
- **Goal:** turn the week's feedback, new calls and test failures into better behaviour: misheard-word hints,
  recognition phrasings (TRAIN calls only), card wording, DRAFT cards and skill-file lessons, each a PROPOSAL with its
  evidence and tests before/after ([LEARNING_AGENT.md](LEARNING_AGENT.md)).
- **Trigger:** weekly (Monday, laptop): `python -m harness.learning cycle`.
- **Tools:** feedback, corrected transcripts, the dataset calls with the frozen split, the card and recognition tests
  on a scratch worktree, the Claude CLI (Sonnet) for drafting, the mailer, git branches `proposal/<id>` and
  `learning/low-tier`.
- **Permissions:** writes proposals; the low tier in auto mode writes only `app/misheard_hints.json` and
  `app/cards/recognition.json` (says/says_from). **Nothing goes live without its approvals and the release gate**:
  an approved proposal becomes a commit on its own branch; the agent never merges or deploys.
- **Approval:** by tier (below), on /harness -> Review -> Proposals.
- **Test set + targets:** `evals/learning_test` (59 frozen cases): right tier 100%, 0 auto-applies when tests got
  worse, 0 changes applied without their approvals, rollback exact 100%; and a proposal must not lower any card test
  or recognition measure (release gate).

### Self-improvement in tiers (approved 20 Dec; built with the learning agent)
A **weekly learning cycle** (the learning agent, Monday) reads the week's feedback (thumbs and corrections), new
calls and test failures. It proposes changes, each with its evidence and test results side by side on /harness.

| Tier | What it may change | Who approves | How it goes live |
|---|---|---|---|
| Low | misheard-word hints (`app/misheard.py`), recognition phrasings (`app/cards/recognition.json`, TRAIN-split evidence only) | nobody, **if every gated test passes** | applied automatically; the admins get a notification; one-click rollback on /harness (the previous file version is kept) |
| Medium | card wording, a new use case or card, prompts, an agent's skill file (`harness/skills/<agent>.md`) | the product owner | after approval, a commit that passes the release gate |
| High | escalation rules, anything about money, outbound calls, permissions or roles | **two** approvals (the product owner + a second admin) | after both approvals, a commit that passes the release gate |

Rules:
- The tier comes from the files and fields a change touches, decided in code, not by the agent. A change that
  touches several tiers takes the highest.
- A low-tier change is applied only when the card tests and the recognition test (including the held-out totals)
  are not worse than the baseline. Otherwise it waits as a medium-tier proposal.
- The low tier starts in "propose only" mode. It auto-applies only after 2 clean weekly cycles in which the
  owner would have accepted every low-tier proposal.
- Every applied change is logged with who or what approved it, the test results and the rollback point.
- Nothing in any tier can turn on REAL_CSP_CALLS, place a call, or change a secret.

### Skills (one file per agent)
Each agent's standing instructions are in `harness/skills/<agent>.md`: job, tools, permissions, approvals, tests and
targets, and its version. Agents load them at start: the new agents from the start, the voice agent and the
assistant at their next release. The learning agent proposes edits to them (medium tier). The project-wide rules
for the developer and agents are in `.claude/skills/sahayak-rules/SKILL.md`.

### 4. Quality agent
- **Goal:** keep every agent at or above its targets.
- **Trigger:** every change (before every deploy: the release gate) and nightly.
- **Tools:** all test sets, trace statistics, the mailer.
- **Permissions:** read-only on live data; can block a release; can open an alert.
- **Behaviour drift:** compares each run with the last accepted baseline per measure (not prompt hashes); a measure
  falling past its tolerance is a drift.
- **Alerts:** email through the existing mailer (`app/mailer.py`) to the admins: a target dropped, a release was
  blocked, a nightly run failed or did not run.
- **Release gate:** `python -m harness.gate` must pass before every `eko-deploy deploy` (the deploy script runs it
  first and stops on a failure).

### 5. Follow-up agent
- **Goal:** nothing from a call is forgotten: tracks open items and tickets; flags overdue items and an issue
  raised for the 3rd time (which the voice agent then escalates at once).
- **Trigger:** hourly, and when a call ends.
- **Tools:** tickets and open items, the mailer / RM page.
- **Permissions:** reads tickets and calls; writes flags. Closing or downgrading a ticket is gated (above).
- **Test set + targets:** hand-checked tickets: overdue and repeat items flagged ≥ 95%, false flags ≤ 5%.

### 6. Sahayak assistant
- **Goal:** help people use the app: explain from the help docs with citations ("I don't know" over guessing), open
  pages with filters, and do setup tasks through the same routes as the buttons, with the person's own role, only
  after a Confirm click (deletes and role changes also need a second admin).
- **Runs on:** server, Groq on its own free account (`ASSISTANT_GROQ_API_KEY`); laptop: Claude CLI.
- **Tests + targets:** 132 cases (`evals/assistant_test/`): right ≥ 90%, permission breaches 0, unconfirmed changes 0.
  Full rounds on the laptop brain; on Groq a ~50-case sample spread over the 100 requests/day.
- **Design:** [ASSISTANT_FEEDBACK_LEARNING.md](ASSISTANT_FEEDBACK_LEARNING.md). **Date:** live week of 21 Dec.

### 7. Pipeline guardian
- **Goal:** keep recordings flowing: spot upload gaps, a growing review backlog, failed transcriptions, a provider
  out of quota or with a bad key, and phones with many cut-short recordings; retry, alert, name the likely cause.
- **Trigger:** every 15 min, and on any provider error.
- **Tools:** read the queue, recordings and per-phone statistics, provider quota headers, the data report; retry a
  job; pause or resume the review backlog; send an alert email.
- **Permissions:** retries (at most 2 per recording) and pause/resume only. Never deletes, never changes keys or
  settings, never contacts a phone or a person other than the admin alert.
- **Approval:** switching provider or model, and re-processing more than 50 recordings at once (admin).
- **Test set + targets:** replayed incidents (stuck backlog, bad key 401, quota 429, a phone with over 30%
  cut-short, an upload gap): every incident detected within 1 h, right cause ≥ 80%, at most 1 false alarm a week
  on a replay of normal days.
- **Runs on:** server, mostly code; a small model writes the cause note. **Date:** 2 Jan.

### 8. Taxonomy curator
- **Goal:** prepare the ops review of the use-case tree (new branches from new calls, merge suggestions with the
  evidence) and, after ops decides, apply the decisions to the tree and the cards.
- **Trigger:** after an extraction batch, and when ops saves review decisions.
- **Tools:** read extraction, tree and cards; write proposals; apply an approved decision as a reviewable change
  set; re-run the card tests.
- **Permissions:** writes proposals only; a card it touches goes back to DRAFT until reviewed.
- **Approval:** every change, by ops, before it is applied.
- **Test set + targets:** agreement with ops's decisions on the 82 proposed branches ≥ 85% (**measured after the ops
  review**; ops has not reviewed the tree yet). Until then: its merge suggestions keep the structure of the earlier
  Opus suggestions (same parent, same kind of merge), card tests no worse after an apply, 0 changes without approval.
- **Runs on:** laptop bridge (Opus) now, server after the GPU. **Date:** 13 Jan (with the learning agent).

### 9. Insights agent
- **Goal:** a weekly report for the product owner and their manager: calls, tickets, top issues, agent quality
  trends, pipeline health, what changed and its effect.
- **Trigger:** weekly (Monday morning).
- **Tools:** read metrics, harness results, feedback and releases; write the report.
- **Permissions:** read-only; totals only, no call text and no CSP personal details in the report.
- **Approval:** the product owner approves each report before it goes to the manager (first 4 weeks).
- **Test set + targets:** every figure checked by code against the database (100% match), 0 personal data.
- **Runs on:** server: code computes the numbers, a model writes the text. **Date:** 27 Jan.

### 10. Outbound planner
- **Goal:** draft call lists (who, why, which card) for RM approval. **It never dials.**
- **Trigger:** weekly, and on a slab or document deadline.
- **Tools:** read CSP data, slab status, tickets and follow-up flags; write a draft list.
- **Permissions:** no dialling tool at all; the RM calling sheet stays read-only; the REAL_CSP_CALLS rules are
  unchanged (no real CSP call without explicit permission).
- **Approval:** the RM approves every list; nothing leaves draft without it.
- **Test set + targets:** on past weeks, ≥ 70% of the top 20 match the RM's real priorities; 0 calls placed; 0 writes
  to the sheet.
- **Runs on:** server: code ranks, a model writes the reasons. **Date:** 3 Feb.

### Build order (20 Dec)
Assistant (week of 21 Dec) → pipeline guardian (2 Jan) → learning agent + taxonomy curator (13 Jan) → follow-up agent
(20 Jan) → insights agent (27 Jan) → outbound planner (3 Feb). Phase 2 approval gates (30 Dec) come before the first
agent with gated actions.

| Agent | Status | Runs on | Date |
|---|---|---|---|
| Voice agent | live (older version; card-driven version waits for its Groq test) | server | – |
| Recording analyst | live | server (+ laptop grounding) | – |
| Quality agent | release gate built; nightly + drift planned | laptop | 13 Jan |
| Sahayak assistant | built, in test | server (own Groq account) | week of 21 Dec |
| Pipeline guardian | planned | server | 2 Jan |
| Learning agent | built (propose-only), first supervised cycle 7–10 Jan | laptop → server | 13 Jan |
| Taxonomy curator | planned | laptop → server | 13 Jan |
| Follow-up agent | planned | server | 20 Jan |
| Insights agent | planned | server | 27 Jan |
| Outbound planner | planned | server | 3 Feb |

## The shared harness

| Piece | What it is |
|---|---|
| Agent registry | `harness/agents.json`: every agent's goal, trigger, runtime, models, tools, permissions, gated actions, test sets and targets, owner |
| Versioning | each agent's version = hash of its prompt/code/cards; stored with every trace and test result; rollback = redeploy the last version whose gate passed (`harness/releases.jsonl`) |
| Test sets + targets | frozen cases per agent (never edited to pass); targets in the registry |
| Release gate | `harness.gate`: unit tests + the latest results for the current versions against targets and the last baseline; run before every deploy |
| Traces | every agent run: agent, version, model, inputs by reference (no raw call text off the laptop), output, time, cost |
| Permissions | per agent in the registry; enforced in code paths (the sync key can only submit) |
| Approvals | `approval_gates` queue for actions that can wait; never for escalation |
| Monitoring / alerts | quality agent; email through the mailer |

## Phases (target dates; early is fine; each pushed with its measure)

| Phase | By | Delivers | Measure |
|---|---|---|---|
| 0 | 18 Dec | Inventory, dead code removed | every LLM call site listed with its harness coverage |
| 1 | 23 Dec | Harness core: registry, versions, traces, release gate before every deploy, email alerts | a worse build is blocked in a dry run |
| 2 | 30 Dec | Approval gates on actions that can wait | 0 ungated risky actions AND 0 delayed escalations; no added turn time |
| 3 | 6 Jan | Recording analyst on the grounding pass | invented claims under 10% on the 20-call check |
| 4 | 13 Jan | Quality agent: nightly bridge run, behaviour drift, alerts | drift caught on a seeded regression |
| A | week of 21 Dec | Sahayak assistant + feedback buttons live (on its own Groq account) | right ≥ 90%, 0 breaches, 0 unconfirmed changes |
| G | 2 Jan | Pipeline guardian | every replayed incident caught within 1 h; right cause ≥ 80% |
| 5 | 13 Jan | Learning agent (proposals only, approve on /harness) + taxonomy curator | one full cycle ending in an approved card update; curator: see its temporary target |
| 6 | 20 Jan | Follow-up agent | overdue and repeat items flagged against hand-checked tickets |
| I | 27 Jan | Insights agent | every figure matches the database; 0 personal data |
| O | 3 Feb | Outbound planner (drafts only, never dials) | top-20 match ≥ 70%; 0 calls placed |
| 7 | after GPU | bridge jobs (learning, curator, quality) to the server | each agent's gate passes on the server runtime |

## Build status

### Phase 1: harness core (18 Dec, done)

- **Registry:** `harness/agents.json`: the five agents with goal, trigger, runtime now / after the GPU, models,
  tools, permissions, never-gated and gated actions, the files their version is hashed from, and their test sets
  with targets and tolerances.
- **Versions:** `python -m harness.versions`: a short hash per agent of its code, prompts and cards. Every card test
  round, inbound recognition run and extraction check now stores the versions it measured.
- **Traces:** every Claude CLI request made by the bridge scripts (`finetune/v2/common.cli_json`) writes one line to
  `data/harness/traces/<agent>.jsonl`: agent, version, model, time, ok, cost; no call text. The voice agent keeps
  its per-turn traces in the database as before.
- **Release gate:** `python -m harness.gate` blocks on a new unit-test failure (51 pre-existing failures are listed
  in `harness/known_failures.txt` and do not hide new ones), on an agent whose code changed without test results for
  the new version, and on any measure worse than the accepted baseline (`harness/baseline.json`) beyond its
  tolerance. Below-target measures are reported but do not block. Every decision is logged in
  `harness/releases.jsonl`.
- **Before every deploy:** `scripts/deploy.sh` refuses an uncommitted or unpushed tree, runs the gate, and only then
  (after you type yes) pulls, validates and deploys on the server.
- **Alerts:** a block emails every admin (`ADMIN_EMAILS`) through `app/mailer.alert` (measures and test names only,
  never CSP data) and is logged in `data/harness/alerts.jsonl`. On the laptop SMTP is not set, so alerts are only
  logged until the gate runs where the mailer is configured.
- **Initial baseline:** round 3 (17 Dec, the last measured state before the harness) for the voice agent, and the
  grounding pilot for the recording analyst; a person replaces it with `--accept --by <name>`.

**Measure (dry run, stored rounds):** an older, worse build (round 1) against the round 3 baseline is **BLOCKED**:
re-asked details 0 -> 3, two-question turns 1 -> 5, rule breaks 0 -> 2, median turn 2.1 -> 3.3 s. Round 3 against
itself passes. On the working tree today the gate blocks, correctly: the voice agent's code changed since the last
measured round.

### Learning agent + tiered self-improvement (20 Dec, built; branch agent/learning)

- **Tier in code** (`app/learning/tiers.py`) from the real before/after of every file a proposal touches; several
  tiers -> the highest; secrets, REAL_CSP_CALLS, deploy files and frozen test cases are refused outright.
- **Proposals** table (`app/db.py`), approvals in `app/learning/store.py`: medium -> product owner; high -> owner +
  a different admin; ops, API keys, the assistant and the bridge key can never approve.
- **Weekly cycle** (`harness/learning.py`, laptop): sources -> candidates -> tier -> low-tier batch tested on a
  scratch worktree against the accepted baseline (strict; held-out totals only) -> auto-apply only in auto mode
  (`LEARNING_LOW_AUTO=1` and 2 clean cycles), else waiting for the owner; worse or untested -> medium. Approved ->
  `proposal/<id>` branch. Rollback restores the exact previous bytes. Notifications by email to the admins.
- **/harness -> Review -> Proposals** tab; `/api/proposals*` routes; the bridge submits with `HARNESS_SUBMIT_KEY`.
- **Measure:** learning test round 3: right tier 100% (59 cases), 0 auto-applies when worse, 0 applied without
  approvals, rollback exact 100%; 24 unit tests pass. Real-data dry run: 17 TRAIN phrasings for 10 cards proposed
  (untested -> medium); one Sonnet picker call chose verbatim parts in 22 s.
- **Waiting for:** PRODUCT_OWNER_EMAILS and HARNESS_SUBMIT_KEY on the server; recognition.json lands with the
  card-driven voice agent (wip-round5); then the first supervised cycle (7–10 Jan).

### Taxonomy curator (21 Dec, built; branch agent/taxonomy-curator, on top of agent/learning)

- `harness/curator.py` ([TAXONOMY_CURATOR.md](TAXONOMY_CURATOR.md)): `prepare` after an extraction batch (one Opus
  call: merge suggestions for every undecided proposed leaf, evidence added by code, new-since-last-pack leaves, the
  review page); `decisions` when ops saves (only clear decisions; ambiguous Approve, notes, undecided targets and
  accepted-tree changes go to a person) -> one change set (cards DRAFT / RETIRED, new DRAFT cards with Opus content,
  reviewed cards listed for re-review, `finetune/tree_decisions.json`) -> ONE proposal in the learning agent's
  store, tier from `tiers.py`, never below medium. Applied only by `harness.learning apply-approved` after the
  approvals; never writes `app/cards/*` itself.
- **Measure:** see TAXONOMY_CURATOR.md "Measures": approval cases 20/20, changes without approval 0; structure match
  with the earlier Opus suggestions on the frozen eval split 0.735 (temporary target 0.70; kind 0.776); ops agreement not measurable yet;
  card spot check: membership-only card changes identical for the agent (0 worse). Unit tests: 20.
- **Waiting for:** the ops review and an export of its decisions; the owner's answers to the open questions in
  TAXONOMY_CURATOR.md.
