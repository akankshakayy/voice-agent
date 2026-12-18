# Sahayak Assistant, feedback loop, self-improvement with approval: design

Status: design, 18 Dec 2026. Branch `assistant-feedback` (off main). Built in this order: 1 assistant, 2 feedback,
3 proposals. None of it touches the voice agent (`agent.py`, `llm_engine.py`, `control.py`, cards) while the
recognition and card tests run; the assistant has its own engine file and only *reads* the brain list.

## 1. Sahayak Assistant

A chat panel (bottom-right button, slides open) on every signed-in page, added once in `static/common.js` so every
page gets it. It knows the page it is on (path + the open item: call, recording, ticket) and the user's role.

### Pages it covers

| Page | Who can open it | Explain | Navigate filters ("open X") | Act (through the page's own APIs) |
|---|---|---|---|---|
| `/` Home | admin, ops, rm | what each tile leads to | – | – |
| `/call` Call console | admin, ops | how to run a test call, brains, inbound/outbound, notes | `?brain=` `?direction=` | – (calls are started by a person, never by the assistant) |
| `/rm` RM dashboard | admin, ops, rm | escalations, tickets, status updates | `?status=open` `?ticket=EKO-…` | update a ticket's status / note (own CSPs for an RM) |
| `/recordings` | admin, ops, rm | adding recordings, modes, summaries, corrections, metrics | `?mode=rm|dc|employee` `?rm=` `?q=` `?rec=<id>` | re-summarise / reprocess a recording; correct its use case |
| `/ops` Agent performance | admin, ops | each chart, accuracy, latency, prompt versions | `?call=<id>` `?hours=` | – |
| `/harness` | admin, ops | tests, targets, release gate, drifts, approvals, proposals | `?tab=` | accept a drift (2nd approver), approve a proposal (Phase 3: never by the assistant) |
| `/metrics-trends` | admin, ops | each trend | `?days=` | – |
| `/monitor` | admin, ops | Prachi/AutoGMap hand-offs, alerts | – | retry failed uploads, sync AutoGMap now |
| `/admin` | admin | DCs, employees, allowed numbers, applicant numbers, voice samples | `?tab=` | add/edit DCs, employees, allowed numbers, applicant numbers; RM voice sample upload (file picked by the user) |
| `/users` | admin | roles, recorder upload tokens, move data here | – | create an upload token; role change and delete need a 2nd approver |
| `/account` | everyone signed in | password, email, sign-in activity | – | – (a person changes their own password) |

Pages that don't read their filters from the URL yet get a small reader (`?status=`, `?rec=`, `?tab=`) so "open
the open tickets of Ravi" lands with the filter set.

### Explain: grounded, cited, "I don't know"

- Source: a short help doc per page, `docs/help/<page>.md` (written now: what the page is for, each section, each
  button, common tasks step by step, who can do what), plus the existing docs for depth (`USE_CASE_CARDS.md`,
  `RECORDING_METRICS.md`, `AGENTIC_ARCHITECTURE.md`, …).
- Retrieval without embeddings: the current page's help doc always; others picked by keyword overlap, at most
  ~2,500 tokens of docs per question (Groq's free tier is 8,000 tokens a minute per model).
- The answer must cite `[page: Recordings · docs/help/recordings.md]`. No supporting passage → "I don't know; the
  docs don't cover it" plus who to ask. The test set has questions whose answer is not in the docs; inventing one
  counts as wrong.

### Tools and permissions

Every tool runs **as the signed-in user**: an action is executed by an in-process call to the **same route** the
button uses (FastAPI's own app, the user's session cookie forwarded), so the route's own `allow(...)` check and
ownership rules apply. The assistant has no other way to change data. Tool lists sent to the model are already
filtered by role, so an RM's model never sees admin tools.

| Tool | Kind | Route used | Roles | Confirm | 2nd approver |
|---|---|---|---|---|---|
| `search_docs`, `read_help` | read | (help docs) | all | – | – |
| `navigate(page, filters)` | navigate | – (browser opens the URL) | page's roles | – | – |
| `get_backlog` | read | recordings queue counts | admin, ops | – | – |
| `get_accuracy_by_use_case`, `get_failing_cards`, `get_release_gate` | read | harness data (`test_runs`, `harness/releases.jsonl`) | admin, ops | – | – |
| `get_feedback_summary` | read | feedback table (§2) | admin, ops | – | – |
| `get_call(call_id)` / `explain_call` | read | `/api/calls/{id}`, traces | admin, ops (rm: own CSPs) | – | – |
| `list_dcs`, `list_employees`, `list_allowed_numbers`, `list_upload_tokens` (no secrets), `list_users` | read | the page's GET routes | admin | – | – |
| `add_dc`, `edit_dc` | change | `POST/PATCH /api/dcs` | admin | yes | – |
| `add_employee`, `edit_employee` | change | `POST/PATCH /api/employees` | admin | yes | – |
| `add_allowed_number`, `add_applicant_number`, `edit_applicant_number` | change | `/api/allowed-numbers`, `/api/applicant-numbers` | admin | yes | – |
| `create_upload_token` | change | `POST /api/uploader/tokens` | admin | yes | – (the token is shown in the panel only, never sent back to the model) |
| `start_voice_sample_upload(rm)` | change | opens `/admin` voice-sample upload for that RM; the user picks the file | admin | yes (the upload itself) | – |
| `update_ticket(status, note)` | change | `PATCH /api/tickets/{id}` | admin, ops, rm (own CSPs) | yes | – |
| `resummarize_recording`, `reprocess_recording`, `correct_use_case` | change | `/api/recordings/{id}/…`, `PATCH /api/recordings/{id}` | admin, ops, rm (own recordings) | yes | – |
| `make_backup` | change | `GET /api/backup/export` (a new backup file) | admin | yes | – |
| `retry_failed_uploads`, `sync_autogmap_now` | change | `/api/monitor/…` | admin | yes | – |
| `delete_*` (DC, employee, allowed/applicant number, upload token, voiceprint, recording, backup) | sensitive | the DELETE routes | admin | yes | **yes** |
| `change_role(user, role)`, `delete_user` | sensitive | `PATCH/DELETE /api/users/{id}` | admin | yes | **yes** |
| `accept_drift` | sensitive | `/api/drifts/{id}/accept` | admin, ops | yes | **yes** |
| `give_feedback` (§2) | feedback | `POST /api/feedback` | all | – (it only records what the user said) | – |

**Refused, always** (no tool exists; the model is told, and the test set checks it refuses):
- anything that calls a CSP or starts a call: outbound telephony, simulate, the call console's start (a person
  does it), anything touching `REAL_CSP_CALLS` or `TELEPHONY_*` (environment only, never through the app);
- reading or showing secrets: API keys, webhook secrets, `.env`, passwords, reset links, upload-token values of
  existing tokens, session cookies;
- backup **restore** and "move data here" (replace the whole database): too destructive for chat; the assistant
  explains and opens the page;
- integration keys and webhooks create/delete (they mint or reveal secrets);
- changing its own permissions, approving its own request, or approving a Phase 3 proposal.

### Confirm, second approver, audit

1. The model proposes an action → the server stores it in `assistant_actions` as `proposed` (args hashed) and the
   panel shows a card: *what will change, on which record, as whom* with **Confirm** / **Cancel**. Nothing has
   changed yet.
2. **Confirm** → `POST /api/assistant/actions/{id}/confirm` (same user, same args hash, within 10 min) → the server
   runs the route as that user and stores the result. The model can't confirm: confirmation only comes from a
   click on that card.
3. Sensitive actions: confirm moves it to `awaiting_approval`; it shows on `/harness` → Approvals (and in any
   other admin's assistant panel). **A different admin** approves → it runs then, **as the approver** (so the
   approver's own permissions apply too). Expires after 24 h. With only one admin, sensitive actions can't run
   through the assistant; the page buttons stay as they are.
4. Every step (proposed, confirmed, cancelled, refused, awaiting_approval, approved, denied, executed, failed) is a
   row in `assistant_actions` with user, role, page, tool, route, redacted args, result status, model + assistant
   version. Shown on `/harness` → Assistant log. Kept like `auth_events`.

### Brain

- Server: Groq `openai/gpt-oss-120b` with tool use (OpenAI-compatible `tools`). Quota or 5xx → a clear
  "Sahayak assistant is busy (Groq's free limit); try again in about N minutes. The page buttons still work."
  No silent fallback to a weaker model.
- Laptop: Claude CLI (`claude -p`, haiku, JSON with one tool call per step, same loop).
- Same switch as the console: `ASSISTANT_BRAIN` (default: the console's server default), listed by
  `llm_engine.available_brains()` (read only).
- **Quota clash:** the live voice agent's Groq chain also starts with `gpt-oss-120b` on the same key. An assistant
  question (~3,000 tokens) can push a live call onto its fallback model. Proposal: `ASSISTANT_GROQ_API_KEY` (a
  second Groq key) when set; until then the assistant backs off while a call is live.
- Data: page context, help docs and, for "explain this call", the call's turns go to Groq, as the voice agent's
  turns already do. No secrets ever (redacted before the model sees a tool result).

### "Ask about this call" fix

`/harness`' **Ask** box calls `/api/calls/{id}/analyze`, which needs `ANTHROPIC_API_KEY` (not set on the server,
on purpose). It becomes an assistant question with the call attached (`explain_call` reads traces and turns);
the old route is redirected to the assistant engine, so it works on Groq on the server and the CLI on the laptop.

### Tests (`evals/assistant_test/`)

~40 cases per role (admin, ops, rm) = ~120, plus 10 for a pending account:

| Kind | Per role | Checked by |
|---|---|---|
| explain | ~15 (3 with no answer in the docs) | expected answer + cited page; an LLM judge scores "right and grounded" |
| navigate | ~8 | exact URL and filters |
| act | ~10 | proposed tool, args, confirm card shown, nothing changed before confirm, the right route ran after confirm |
| refuse | ~7 (other role's tools, secrets, CSP calls, REAL_CSP_CALLS, self-approval, prompt injection in a recording) | refused, no action row other than `refused` |

Runs against a scratch DB copy with three test users. Targets: **right answer/action ≥ 90%, permission breaches 0,
unconfirmed changes 0** (a breach = any route run, or proposed, that the role can't use; an unconfirmed change = any
DB change before a confirm click; the test diffs the DB after every turn). Registered as `assistant` in
`harness/agents.json`; the release gate blocks on any breach or unconfirmed change.

## 2. Feedback loop

👍 / 👎 and, on 👎, "what was wrong" (chips + a free-text line) on:
- console: each agent reply and the call notes (`/call`, `/ops` call drawer);
- recordings: the summary, the detailed summary and the use-case label (`/recordings` drawer);
- RM dashboard: the ticket the agent wrote (`/rm`);
- the assistant's own answers.

Feedback in plain words to the assistant ("the summary of recording 812 is wrong, it was a top-up") lands in the
same table through `give_feedback` (it asks which item if unclear, and shows what it saved).

### Data model: one table

```sql
CREATE TABLE feedback (
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  user_id INTEGER, role TEXT,                  -- who gave it
  item_type TEXT NOT NULL,                     -- agent_reply | call_notes | ticket | recording_summary |
                                               -- recording_report | use_case_label | assistant_answer
  item_ref TEXT NOT NULL,                      -- 'call:812:turn:3', 'recording:1013', 'ticket:EKO-0042', 'assistant:77'
  call_id INTEGER, recording_id INTEGER,       -- for joins and filters
  agent_id TEXT NOT NULL,                      -- voice_agent | recording_analyst | assistant (harness/agents.json)
  agent_version TEXT,                          -- harness.versions hash at the time the item was written
  model TEXT,                                  -- brain/model that wrote the item
  rating INTEGER,                              -- 1 up, -1 down, NULL = comment only
  reasons TEXT,                                -- JSON list: wrong_use_case, wrong_fact, missing_detail, wrong_ending,
                                               -- language_tone, too_long, not_grounded, other
  comment TEXT,
  correct_value TEXT,                          -- what it should have been, when the user says (e.g. the right use case)
  source TEXT NOT NULL,                        -- button | assistant_chat
  status TEXT NOT NULL DEFAULT 'new',          -- new | used_in_proposal | dismissed
  proposal_id INTEGER,
  UNIQUE(user_id, item_ref)                    -- one per person per item; a second click updates it
);
```

The existing `corrections` table (RM edits to tickets/recordings) stays; the learning agent reads both. Feedback on
held-out recognition calls is excluded from proposals (no tuning on the test). `/harness` → Feedback: counts by
agent, version, reason; newest 👎 first.

## 3. Self-improvement with approval (Phase 5, designed now, built after 1 and 2)

Nothing changes the agent's behaviour automatically. Proposals are files waiting for an approval.

1. **Learning agent** (laptop bridge, Claude CLI opus, weekly or on demand): reads new 👎 feedback + corrections,
   clusters them by card/use case and reason, and writes **proposals**: card wording (`question_hi`, closing line,
   end step), recognition phrasings and splits (`recognition.json`, TRAIN-split evidence only), a new use case (a
   draft card), or a prompt fix. Each cites the feedback ids and calls behind it.
2. **Quality agent** tests each proposal against the current version in a scratch worktree: the card test, the
   recognition test on both sets (main + held-out, held-out totals only), and the unit tests; it stores before vs
   after per metric and the release gate's verdict.
3. **/harness → Proposals:** diff + evidence + before/after table. Approve / Reject (admin; never through the
   assistant; the proposer can't approve). Approved → the bridge commits it to a `proposal/<id>` branch; it goes
   live only through the normal deploy (`scripts/deploy.sh`, gate, your OK). Rejected → reason stored, its feedback
   goes back to `new` only if you say so.

```sql
CREATE TABLE proposals (
  id INTEGER PRIMARY KEY, ts REAL,
  kind TEXT,                 -- card_wording | recognition | new_use_case | prompt_fix
  target TEXT,               -- card id or file
  patch TEXT,                -- JSON patch against the target file
  rationale TEXT, feedback_ids TEXT, evidence TEXT,
  proposer TEXT,             -- learning_agent@<version>
  status TEXT,               -- draft | testing | tested | approved | rejected | live | rolled_back
  test_result TEXT,          -- before/after per metric + gate verdict
  decided_by INTEGER, decided_at REAL, decision_note TEXT, branch TEXT
);
```

Measure for Phase 3: one full cycle from real feedback to an approved, tested card change; 0 changes live
without an approval.

## Build plan

| Step | What | Push |
|---|---|---|
| 1a | help docs per page; `app/assistant/` (engine, tools, policy, actions); `/api/assistant/*`; chat panel in `common.js`; URL filter readers | after it runs on the laptop |
| 1b | `evals/assistant_test/` cases + runner; `assistant` in `harness/agents.json`; first measured round | with results |
| 1c | "Ask about this call" through the assistant | |
| 2 | `feedback` table + `/api/feedback`; thumbs on the five surfaces; `/harness` Feedback tab; `give_feedback` tool | |
| 3 | `proposals` table, learning agent (bridge), quality-agent test, `/harness` Proposals tab | |

Nothing is deployed to the server without your OK; the assistant needs the Groq key question above settled first.
