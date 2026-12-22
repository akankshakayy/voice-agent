# Approval step (Phase 2)

One approvals inbox for every agent. When an agent wants to do something that is gated, it asks the inbox. The
request waits there until the right people approve or deny it. After the last approval it needed, the action runs
once, through code its agent registered. Escalations never wait.

- Code: `app/approvals_step.py` (tables `approval_requests` and `approval_events`).
- API: `GET /api/approvals-inbox?status=`, `POST /api/approvals-inbox/{id}/approve` and `…/deny` (in `app/main.py`).
- Page: /harness → **Review: approvals · log · feedback** → **Approvals** (`static/harness-review.js`). You can also
  open it with `/harness?tab=approvals`.
- Registry: `harness/agents.json` → `approval_step`. This is a harness-level entry, not an agent. Its version is a hash
  of `app/approvals_step.py`.
- Tests: `tests/test_approvals_step.py` (unit tests) and `evals/approval_test/` (204 frozen synthetic scenarios). The
  release gate reads the scenario results (`approval_scenarios`).

## Who approves (decided in code)

| Request | Who approves |
|---|---|
| tier **medium**, and tier **low** while the learning agent is in propose-only mode | the **product owner** |
| tier **high** | the **product owner and a different admin**, in either order. The same person twice counts once. Two admins without the owner are not enough. |
| the assistant's sensitive actions (deletes, role changes; policy `second_admin`) | **another admin**, not the person who asked. This is the assistant's existing rule, unchanged. |

- **Product owner:** set by `PRODUCT_OWNER_EMAILS` (comma-separated). If that is not set, the first address in
  `ADMIN_EMAILS` is the owner. The owner must also be an admin in the app. The learning agent's store uses the same
  rule.
- **Who can never approve:** ops, RMs, API keys (including the read-only analysis key), the bridge key, any agent
  (including the assistant acting on its own), and the person who asked.
- **Who can deny:** any admin signed in as a person. One denial closes the request. The person who asked for an
  assistant action cancels it in the chat instead.
- **Approving through the chat:** someone can approve from the assistant chat only by clicking Confirm on that exact
  assistant action. The approval is then that person's own, and the audit records it as `assistant-confirmed (action
  #N)`. If the assistant's header comes without that person's confirmed action, the request is refused (403).

### Tier when the agent gives none

The tier comes from the agent's `gated` list in the registry. It is **medium**, or **high** when the action touches
money, escalation, outbound calls or permissions. The check is a word match on the action name: settlement, refund,
payment, commission, fee, charge, outbound, dial, call_list, permission, role, user, key, secret and webhook.

Today that gives:

| Agent | Action | Tier |
|---|---|---|
| voice agent / follow-up agent | `close_ticket`, `downgrade_ticket` | medium |
| voice agent | `settlement_account_change` (money), `outbound_call_list` (outbound) | high |
| pipeline guardian | `switch_provider_or_model`, `reprocess_more_than_50` | medium |
| recording analyst | `new_tree_branch` | medium |
| learning agent | `card_change`, `playbook_change` | medium; the agent normally sends its own tier from `app/learning/tiers.py` |

If an action is **not** on the agent's list, it still waits (fail closed). Its reason in the audit says "not on the
gated list".

## Escalations are never delayed

`gate(agent, action, payload, run=…)` is the function every agent calls. For `escalate`, hand-over, transfer to a
person, and anything on the agent's `never_gated` list, it runs `run(payload)` at once. It writes nothing to the
database and waits for nothing. Asking the inbox to queue an escalation is refused with an error.

The overhead is measured. The check costs about **0.2 µs** and `gate()` on an escalation about **0.3 µs**, against a
target of ≤ 50 µs. The voice agent's files are not touched in this release, so its turn time is unchanged.

The old `app/approval_gates.py` (the "Phase 3" `/api/approvals/*` routes) listed `escalate` and `create_ticket` as
needing approval. Nothing calls it, and nothing must ever start calling it. It is left in place, unused, for the old
routes. New code uses `app/approvals_step.py`.

## Lifecycle and audit

```
waiting ── approve (enough approvals) ──> approved ──> executing ──> executed | approved_manual | failed
   │                                         └── (no executor here) stays "approved": the agent picks it up
   ├── deny ──> denied
   └── past expires_at ──> expired        (default 7 days; guardian 72 h; assistant 24 h after Confirm)
```

- **Exactly once:** a single SQL `UPDATE … WHERE status=…` moves a request to `approved`, and another moves it to
  `executing`. Only one caller can win each step, so the executor runs once. Decisions are also serialised, so two
  admins clicking at the same moment never lose an approval. Approving a decided request again is refused with 409.
- **Audit:** `approval_events` records every step: requested, approved (1 of 2), approved, executed, denied or
  expired. Each step has who, when, and where from (`page`, `assistant-confirmed (action #N)` or `system`).
- **Idempotent requests:** a request with a `source_ref` (for example `guardian_proposals:12`) is never created twice.
- **Email:** a new request emails the people who can approve it. For medium that is the owner. For high it is the
  owner plus `ADMIN_EMAILS`. For the assistant it is the admins other than the person who asked. The email holds the
  agent, the action, the summary, the tier and a link to `/harness?tab=approvals`. It never holds call text. Email is
  off without SMTP, and `APPROVALS_EMAIL=0` turns it off. The guardian's requests are not emailed again, because its
  own alert already goes to the admins and now carries the inbox link.
- **Background:** a sweep runs once a minute. It marks expired requests and brings new assistant sensitive actions
  into the inbox.

## Wired agents

### Pipeline guardian

- `guardian.propose()` still writes `guardian_proposals` (status `waiting_approval`). It now also puts the proposal
  in the inbox. The guardian itself never executes a gated action. Its replay gives the same numbers as before:
  detected within 1 h 1.0, right cause 1.0, false alarms 0.5/week, gated actions executed 0.
- **`reprocess_more_than_50`, approved:** code runs `guardian.reprocess_approved()`. It retries the failed recordings
  the guardian would retry. It skips missing audio, a missing key, and any recording that already had 2 guardian
  retries. It retries at most the number approved, and never more than 500. The result is logged on the incident
  ("re-processed N recordings (approved by …)"), and the proposal becomes `done`.
- **`switch_provider_or_model`, approved:** this becomes `approved_manual`, with instructions to do it by hand. The
  app never changes its own settings. Someone sets the new chain on the server and releases it through the gate. The
  proposal becomes `approved_by_hand`.
- A denied or expired request sets the proposal to `denied` or `expired`. The guardian may then propose again on a
  later incident.

### Assistant (sensitive actions)

- The assistant's code is unchanged: `app/assistant/actions.py`, its route `/api/assistant/actions/{id}/approve` and
  its 132-case test. Rows in `assistant_actions` that are `awaiting_approval` appear in the inbox as `second_admin`
  requests.
- **Approve in the inbox:** this calls `actions.decide()`, the same function as the old route. The action runs
  through its own route, as the approver, and is logged in `assistant_actions` as before.
- **Decided on the old route** (or cancelled or expired there): the inbox row closes with that status.

### Voice agent and follow-up agent (later release)

The voice agent's files are not changed here. When it gets gated actions (closing or downgrading a ticket), it will
call:

```python
from app import approvals_step
out = approvals_step.gate("voice_agent", "close_ticket", {"ticket_id": t, "call_id": c},
                          summary="CSP says it is solved", evidence={"call_id": c})
# out["status"] == "waiting": tell the CSP it will be closed after a check; do NOT close it now
approvals_step.gate("voice_agent", "escalate", {...}, run=hand_over)   # runs at once, always
```

It also registers an executor once at import, for example `approvals_step.register_executor("voice_agent",
"close_ticket", fn)`, where `fn(request_row, approver, token) -> ("executed", result)`. Until an executor is
registered, an approved request stays `approved` and the agent reads it with `approvals_step.get(id)`.

### Learning agent

- Every proposal the laptop submits (`store.submit`) and that waits for people is also one inbox request, with
  `source_ref` `proposals:<id>`. Cards and recognition phrasings ask for `card_change`; everything else asks for
  `playbook_change`. The tier is the one from `app/learning/tiers.py`. A refused change is never queued.
- There is one decision, whichever page it is made on. Approve or Deny on the **Proposals** tab decides the inbox
  request, and the inbox writes the result back to the proposal, including a first approval of two.
- Approving changes no file on the server. The request stays `approved` until the laptop has made the commit on
  `proposal/<id>`; then it becomes `executed`. The change still ships only through the release gate.
- An undecided request expires after 30 days. The proposal becomes `stale` and its feedback counts again.
- If the laptop withdraws a proposal (its file changed since), the request becomes `cancelled`.

## Settings

| Setting | What |
|---|---|
| `PRODUCT_OWNER_EMAILS` | the product owner (comma-separated). If not set, the first of `ADMIN_EMAILS` is used. Without either, medium and high requests can't be approved, and the page says so. |
| `ADMIN_EMAILS` | the admins who are emailed for high-tier and assistant requests |
| `APPROVALS_EXPIRE_DAYS` | the default expiry (7) |
| `APPROVALS_EMAIL=0` | turns approval emails off |

## Measures (the release gate checks them)

Run `python -m evals.approval_test.run`. Its result is written to `data/approval_tests/round<N>/results.json`.

| Measure | Target | Round 1 |
|---|---|---|
| ungated risky actions executed | 0 (hard) | 0 |
| delayed escalations | 0 (hard) | 0 |
| wrong-approver approvals accepted | 0 (hard) | 0 |
| right-approver approvals refused | 0 | 0 |
| executed twice | 0 (hard) | 0 |
| wrong tier | 0 | 0 |
| gated actions covered (every agent's registry list) | 1.0 | 1.0 |
| approval-check overhead | ≤ 50 µs | 0.18 µs |
| escalation overhead through `gate()` | ≤ 50 µs | 0.29 µs |

The scenario set has 204 cases. Each gated action of each agent is tried with every approver combination:

- the owner, a second admin and a third admin;
- ops and an RM;
- an API key and the read-only key;
- the bridge;
- the assistant acting as an agent;
- the person who asked.

Each action also gets an expiry case, a replay after it ran, 8 concurrent approvals, and a denial. On top of these
are the learning agent's low and high tiers, an action missing from the registry, the assistant's second-admin rule,
and 8 escalations.

The set catches real faults. With "any admin is the owner", it reports 24 wrong approvals accepted. With escalations
gated, it reports 8 delayed escalations. With API keys and the bridge allowed, it reports 11.
