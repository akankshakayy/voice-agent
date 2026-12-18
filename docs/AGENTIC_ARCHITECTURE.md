# Agentic architecture for Eko Sahayak (design approved 18 Dec 2026, with changes)

Five agents share one harness. Every agent has a goal, a trigger, tools, permissions, what needs a person's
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
- **Goal:** turn new calls into better cards: new calls → extraction → tree placement → proposed nodes for ops →
  regenerated cards → test rounds → a PROPOSED card/playbook update.
- **Trigger:** weekly, or N new transcribed calls.
- **Tools:** the offline pipeline (`finetune/*`), the card tests.
- **Permissions:** writes proposals only. **Nothing goes live without your approval**: an approved proposal becomes
  a commit, which then passes the release gate like any change.
- **Approval:** every card or playbook change (diff + test results side by side on /harness).
- **Test set + targets:** a proposal must not lower any card test target or recognition (release gate).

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

### Later
- **Outbound planner:** proposes who to call and why (slab, documents); **always approved** by a person; the
  REAL_CSP_CALLS rules are unchanged (no real CSP call without explicit permission).
- **Ops Q&A assistant:** answers ops questions from calls, tickets and the tree; read-only.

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
| 5 | 20 Jan | Learning agent: proposals only, approve on /harness | one full cycle ending in an approved card update |
| 6 | 27 Jan | Follow-up agent | overdue and repeat items flagged against hand-checked tickets |
| 7 | after GPU | bridge jobs to the server; outbound planner, ops Q&A | each agent's gate passes on the server runtime |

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
