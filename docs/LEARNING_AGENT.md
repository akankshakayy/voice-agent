# Learning agent and tiered self-improvement (built 20 Dec 2026; admin-only feedback and assistant help docs 21 Dec; due 13 Jan 2027)

The learning agent turns the week's feedback **given by admins**, new transcribed calls and test failures into
**proposals**. Code
decides each proposal's tier from the files and fields it touches; people approve; the release gate decides what
ships. It never merges, deploys, or calls anyone. Design: [AGENTIC_ARCHITECTURE.md](AGENTIC_ARCHITECTURE.md)
("Learning agent", "Self-improvement in tiers"), [ASSISTANT_FEEDBACK_LEARNING.md](ASSISTANT_FEEDBACK_LEARNING.md)
section 3. Skill: [harness/skills/learning_agent.md](../harness/skills/learning_agent.md).

## Pieces

| Piece | File | What it does |
|---|---|---|
| Tiers | `app/learning/tiers.py` | `classify(changes)`: low / medium / high / refused from the real before/after texts (JSON key paths, Markdown sections, added text). The model's claims are ignored. |
| Store + approvals | `app/learning/store.py`, table `proposals` (`app/db.py`) | create, list, approve (owner; high: owner + a different admin), deny, roll-back request, bridge submit, clean-cycle count |
| Cycle | `harness/learning.py` | sources, candidates, tests before/after, low-tier auto-apply and rollback, approved -> branch, sync with the server |
| Pinned hints | `app/misheard_hints.json` (read by `app/misheard.py`) | the only file a misheard-hint proposal writes; empty until a proposal is applied |
| API | `app/main.py` `/api/proposals*` | list (admin, ops), approve / deny / rollback (admin, never through the assistant), submit (bridge key) |
| UI | `static/harness-review.js` | /harness -> Review -> **Proposals**: tier and why, diff and evidence, tests before -> after, approvals, Approve / Deny / Roll back |
| Admin-only filter | `harness/learning.py` `admin_only` | every feedback source (local, `--feedback-file`, `--from-server`) and every feedback builder keeps only rows with role exactly `admin` |
| Assistant help | `harness/learning.py` `assistant_help_candidates`, `check_help_edit`; `app/feedback.py` `attach_assistant`; `/api/feedback?context=1` | admins' 👎 / typed corrections on the assistant's answers -> an edit of the cited help section or a new section |
| Test set | `evals/learning_test/` | 108 frozen cases on synthetic fixtures (59 from 20 Dec + 49 from 21 Dec) -> expected tier, status, file state |
| Unit tests | `tests/test_learning.py` | 34 tests |

## Tiers (decided in code)

| Tier | Files and fields | Goes live |
|---|---|---|
| low | `app/misheard_hints.json` `pairs`; `app/cards/recognition.json` `cards.<id>.says` / `says_from` (or a new entry with only those) | auto mode: applied when the tests are not worse; propose-only (default): the product owner approves |
| medium | help docs (`docs/help/*.md`: the assistant's own files, never low), card wording (`reviewed.json`, `generated.json`, `slots.json`), a new DRAFT card, recognition `splits` / `not_when` / `open_ticket_first`, other fields of the hints file, prompts and other code, skill files (`harness/skills/*.md`), other registry fields | the product owner approves |
| high | card `end_step`, `handover`, `outbound`, `never_say`, `direction`, `not_for_agent`; any new text value about money (₹, a figure with rupees or %, refund, charges, fee, commission, cashback, penalty, waive, settlement/bank account change), escalation (escalate, hand over, transfer, supervisor) or outbound calls (dial, call list); skill-file Tools / Permissions / Needs approval sections; registry permissions, gated, tools, runtime, owner or a whole agent entry; in a help doc: a section about refusals, roles, permissions, approvals, access or secrets, and any text about refusals, roles, permissions, approvals, passwords, tokens or secrets added, or about those, money, escalation or outbound calls removed; `app/auth.py`, `app/approval_gates.py`, `app/integrations.py`, the assistant's policy and actions, telephony/outbound code | the product owner and a different admin |
| refused | `.env*`, secrets (`*_API_KEY=`, `SECRET`, `PASSWORD`, `TOKEN`), anything mentioning `REAL_CSP_CALLS`, deploy files (`scripts/deploy.sh`, `deploy/`, `Dockerfile`, `start.sh`, `eko-deploy.toml`), `data/`, `.claude/`, the gate's baseline / known failures / release log, frozen test cases; a recognition phrasing whose source call is not TRAIN-split | never; stored as refused for the record |

A change touching several tiers takes the highest. Only new JSON string values are scanned for money / escalation /
outbound words (keys like `"handover": []` are not), and low-tier files are not scanned (they hold what people said).

## Learning only from admins (product owner, 21 Dec)

Anyone signed in (admin, ops, RM) can give feedback, in the buttons (👍/👎 with a reason and a few words) or by
typing to the assistant ("that was wrong, it should say ..."). All of it is saved and shown on /harness -> Review ->
Feedback. **The app learns only from feedback given by an admin, and only through approval:**

- Every feedback source of the weekly cycle (`feedback_rows` for the laptop database or `--feedback-file`,
  `server_sources` for `--from-server`) keeps only rows whose `role` is exactly `admin`. Ops, RM, pending, a missing
  or empty role, or anything else ("Admin") is never used; each builder filters again (defence in depth). The role is
  the one stored with the feedback when it was given.
- The cycle report (`data/learning/cycles/<cycle>.json`) counts the rest: `"not_learned_from_by_role": {"ops": 3,
  "rm": 5}`, next to `learned_from`.
- Measured: the learning test's `learned_from_non_admin` (proposals whose feedback ids include a non-admin row) is a
  hard zero in the release gate.
- Not covered by this rule (open question for the owner): misheard-word pins come from corrected transcripts (the
  "fixed by 2 people" rule), which ops and RMs make on /recordings; they are corrections, not feedback rows.

## Assistant answers -> help-doc proposals (`assistant_help`)

The Sahayak assistant answers only from `docs/help/*.md` and cites `docs/help/<file>.md#<section>`; its answers are
in `assistant_messages` with `citations_json`. So the way to make it answer better is to fix the help doc.

1. **Source.** An admin's 👎, or an admin's typed correction (a right value, from the chat or the buttons), on an
   assistant answer (`item_type = assistant_answer`). The row comes with the question (the person's message just
   before the answer), the answer, the page and the citations (`app/feedback.attach_assistant`; on the server
   `GET /api/feedback?context=1`, attached to admins' rows only). An admin's 👍 is recorded as **keep** evidence (in
   the cycle report and on any proposal for the same section), never as a change.
2. **Target.** The first cited section that still exists; when the answer cited nothing (for example "Sorry, I
   couldn't finish that"), a **new section** in the page's help doc (`helpdocs.PAGE_DOC`, else `index.md`). Feedback on
   the same section is one proposal; each uncovered question is its own.
3. **Draft.** The laptop Claude CLI (Sonnet, `cli_json` drops `ANTHROPIC_API_KEY`, waits for `data/locks/timing.lock`,
   one call at a time) gets the target section's current text, the feedback (reason, comment, right value, question,
   answer) and the cited passages, and returns the section's complete new text (or a heading + text for a new
   section). Code splices it in; the model never writes a file.
4. **Check** (`check_help_edit`, in `run_cycle`): exactly one change, in the target file (a `docs/help/<name>.md` that
   exists), only lines of the target section added or changed, no heading added, removed or renamed (citations stay
   valid); a new section only appends one new section and changes nothing else; a draft that changes nothing is
   rejected. A draft for another file or section, or for a non-help path, is stored as **refused** (for the record,
   never approvable) and nothing is read or written outside `docs/help`.
5. **Tier** (`tiers.py`, never lowered): help docs are the assistant's files, so at least **medium** (the product
   owner approves). **High** (owner + a different admin) when the section is about refusals, roles, permissions,
   approvals, access or secrets, when the draft adds text about those (or passwords, tokens), money or escalation, or
   removes text about any of them. `REAL_CSP_CALLS` or a secret in a changed line: refused.
6. **Evidence** on the proposal: the feedback ids and text, question, answer (clipped), the cited passages, the
   keep (👍) ids for the same section. No call text.
7. **Approval and release.** As for every proposal: approve on /harness (Review -> Proposals); then
   `apply-approved --base <the assistant's live line, e.g. origin/assistant-on-live>` makes one commit on
   `proposal/<id>` (stale if the section changed there since). The help docs are in the assistant's `files`
   (`harness/agents.json`), so the change gives the assistant a new version, and **the release gate requires the
   assistant's own test (132+ cases: right >= 90%, permission breaches 0, unconfirmed changes 0) on that exact
   version before it can go live**; then the normal release (merge, `python -m harness.gate`, deploy).

The voice-agent card and recognition tests are not run for `assistant_help` proposals (`--test-all` skips them): they
do not touch the voice agent.


## The weekly cycle (laptop)

```bash
.venv/bin/python -m harness.learning status          # skill version, clean cycles, auto mode, timing lock
.venv/bin/python -m harness.learning cycle           # the cycle (Monday)
.venv/bin/python -m harness.learning sync            # send proposals to /harness, fetch decisions, do asked rollbacks
.venv/bin/python -m harness.learning apply-approved --base origin/main   # approved -> branch proposal/<id>
.venv/bin/python -m harness.learning rollback <id>   # low tier: the exact previous file version back
```

1. **Load the skill** (`harness/skills/learning_agent.md`): its version is stored with every proposal and its text
   is given to the model when drafting.
2. **Sources:** feedback rows since the last cycle with status `new`, **admins' rows only** (`--feedback-file` for an
   export from the server), corrected transcripts (`app/misheard.pairs`), dataset calls with the frozen split
   (`data/finetune/v2/split.json`), the newest MAIN inbound recognition round (which cards are missed; never the
   held-out set).
3. **Candidates** (one proposal each; all hint pins of a cycle are one proposal, all phrasings one proposal, so a
   rollback puts back exactly one file version):
   - misheard hints: pairs corrected on enough calls that miss only "fixed by 2 people"; blocked pairs never;
   - recognition phrasings: CSP openings of TRAIN-split instances, missed cards first, at most 2 per card; the model
     (one Sonnet call per card) picks the shortest verbatim part or "" for a garbled opening; code checks it is
     verbatim, has no masked or 3+ digit numbers, and copies no line of any frozen test set (card cases, inbound main
     and held-out); `check_train_only` refuses any phrasing without a TRAIN source call;
   - card wording: 2+ thumbs-down (or 1 with a right value) on one card for one reason; the model drafts one field;
   - new card: 2+ "wrong use case" whose right value names no existing card; a DRAFT card in `generated.json`;
   - skill lesson: 3+ thumbs-down on one agent for one reason; one line under "Lessons from feedback";
   - assistant help: each admin 👎 / typed correction on an assistant answer -> the cited help section (or a new one);
     rows used here are not used again for a skill lesson.
4. **Tier** in code; a proposal identical to an open or applied one is not made again.
5. **Tests**: all low-tier changes of the cycle are tested together on a scratch git worktree
   (`data/learning/scratch/<cycle>/repo`, outputs never in the shared rounds): inbound recognition main + held-out
   (totals only) and the 108-case card test with its judge. Compared with the accepted baseline
   (`harness/baseline.json`; held-out from the newest stored round until a held-out baseline is accepted).
   **Strict:** no measure may drop at all, except turn time (shared account) within the gate's 0.5 s. Not worse ->
   stays low; worse or could not run -> becomes **medium** (`base_tier` stays low). `--test-all` also tests medium and
   high proposals; otherwise they are tested when their branch goes through the release gate.
6. **Apply** (auto mode only, low only): files written in the `learning/low-tier` worktree
   (`data/learning/worktrees/`), the previous bytes kept in `data/learning/rollback/<id>/`, a commit on that branch,
   and an email to the admins (`app/mailer.alert`, logged in `data/learning/notifications.jsonl`).
7. **Record** `data/learning/cycles/<cycle>.json` and the state for the next cycle.

Every Claude CLI job (drafting, test runs) first waits while `data/locks/timing.lock` exists, and runs at most 2 CLI
calls at a time.

## Approvals

- low (propose-only), medium: the **product owner** (`PRODUCT_OWNER_EMAILS`, else the first of `ADMIN_EMAILS`).
- high: the product owner **and** a different admin, in either order; the same person twice counts once; two
  non-owner admins are not enough.
- Deny: any admin; the proposal's feedback goes back to `new`.
- Never: ops (read-only), API keys (the read-only analysis key included), the Sahayak assistant (routes refuse its
  header), the bridge key (it can submit and report, never approve; the server recomputes the tier and never lowers
  it).
- An approved proposal becomes one commit on `proposal/<id>` from `--base`; if a target file changed on the base since
  the proposal was made, it is marked **stale** instead. Shipping it is the normal release: merge after review, the
  card tests for the new voice-agent version, `python -m harness.gate`, deploy.

## Auto mode for the low tier

Off by default (`LEARNING_LOW_AUTO=0`). It turns on only when `LEARNING_LOW_AUTO=1` **and** the last 2 weekly cycles
with low-tier proposals were clean: the owner approved every low-tier proposal (a denial or a rollback resets the
count; an undecided cycle is not clean). Even in auto mode a low change is applied only when its tests are not worse.

## Rollback

`rollback(<id>)` checks the file is still exactly what the proposal wrote (if a later change touched it, that one is
rolled back first), puts back the kept bytes, checks their hash against the version before the proposal, commits on
`learning/low-tier`, and notifies the admins. On /harness, **Roll back** marks the proposal `rollback_requested`; the
next `sync` on the laptop performs it.

## The server side

The proposals table is on both sides. The bridge sends proposals with `HARNESS_SUBMIT_KEY` (header `X-Harness-Key`,
route `/api/proposals/submit`, closed while the key is unset) and reads decisions with the read-only
`ANALYSIS_API_KEY`. Real call text stays on the laptop: proposals carry ids as evidence; the only CSP words they
carry are the verbatim phrasings that would go into `recognition.json` (in git) anyway.

## Measured (21 Dec: admins only + assistant help)

- `evals/learning_test` round 4 (108 cases = the 59 frozen ones unchanged + 49 new, final code, learning agent
  version 0a87a44ce12e): right 100%, right tier 100%, auto-applied when worse 0, applied without approvals 0,
  learned from non-admin feedback 0, rollback exact 100%. New cases: 11 help-doc tiers, 9 help cycles (wrong
  section, wrong file, two files, added heading, no target: refused; nothing applied in auto mode), 9 approvals
  (medium: owner only; high: owner + a different admin; ops, read-only key, two non-owner admins: not enough; a
  refused draft never approvable), 20 feedback cases (ops / rm / pending / no role / "Admin": 0 proposals and 0 model
  calls; admin 👎 -> medium edit, uncited -> new section, typed correction -> edit, refund text or refusals section ->
  high, 👍 -> keep only, draft for another section / file / a code file / with a heading -> refused, admin + ops + rm
  -> one proposal with the admin's id only, ops on a card -> nothing, admins on a card -> card wording).
- Unit tests: `tests/test_learning.py` 34 passed (10 new).
- Smoke with the real drafter (laptop CLI, Sonnet, synthetic fixtures, one call each): the cited-section case gave a
  one-line edit of the drawer section (medium); the "how many agents" case first drafted a section telling the
  assistant what to say, so the prompt now forbids instructions in help docs and asks for an empty text when the facts
  are missing; rerun: no proposal, reported under `assistant_missing_facts` ("the list and count of agents is
  missing; an admin must supply it").
- Whole unit suite, each file in its own process: 17 failures, all in `harness/known_failures.txt`; 0 new
  (`test_telephony.py::test_a_call_goes_through_the_agent_and_logs_latency` failed once while other jobs ran and
  passed 3 of 3 reruns: timing-flaky, unrelated).

## Measured (20 Dec)

- `evals/learning_test` round 3 (59 cases, final code; rounds 1-2 on earlier versions, same totals): right tier 100%, 0 auto-applies when tests were worse or missing, 0 changes
  applied without their approvals, rollback exact 100%. (Round 1 first ran with 1 wrong tier: the key
  `"handover"` of a new card was read as escalation text; fixed in code by scanning only new JSON values, not by
  editing the case.)
- Unit tests: `tests/test_learning.py` 24 passed.
- Dry run on the laptop's data (scratch DB copy, no tests): 0 misheard candidates (no corrected transcripts on the
  laptop: live data is on the server); 17 phrasings for 10 cards from 103 CSP-opened TRAIN instances, stored as
  medium because untested. First-sentence snippets are often garbled speech-to-text, so the cycle uses the model
  picker: one Sonnet call (22 s) for `withdrawal_not_received` picked 2 verbatim parts from TRAIN calls.

## Port onto the live line (22 Dec)

- Ported alone, without main's card-driven voice agent: no `app/cards/`, no `calls.card_id`. Until that release the
  cycle proposes misheard hints, skill edits and assistant help-doc edits; card and phrasing proposals start with it.
- Proposals wait in the one approvals inbox ([APPROVAL_STEP.md](APPROVAL_STEP.md), "Learning agent").
- The taxonomy curator is not on the live line: it runs only on the laptop and needs the cards (`app/cards`,
  `finetune/build_cards.py`). The server already takes its proposals (`taxonomy_change` waits as `card_change`).
- Fixed: `sync` sends the laptop's status before it fetches decisions, and the server accepted `proposed` for a
  proposal already approved or denied, so the next sync undid the decision. The server now accepts only the moves in
  `store.BRIDGE_MOVES`.

## Open before it goes live

- The server must run the `/api/feedback?context=1` route (this branch) before `cycle --from-server` gets the
  assistant answers' questions and citations; until then admin 👎 on answers have no citation and become "new
  section" targets.
- `apply-approved --base` for `assistant_help` proposals: the assistant's live line (`origin/assistant-on-live`
  today), not `origin/main`, else the help files may be stale or missing.

- `PRODUCT_OWNER_EMAILS` and `HARNESS_SUBMIT_KEY` are set on the server (21 Dec) and listed in `eko-deploy.toml`.
- `app/cards/recognition.json` is on `wip-round5` (the card-driven voice agent), not on main: recognition proposals
  only make sense once that release lands; until then `--base wip-round5` for their branches.
- Add `app/misheard_hints.json` and `app/cards/recognition.json` to `voice_agent.files` in `harness/agents.json` with
  the card-driven voice agent's release, so a change to them changes the voice agent's version and the gate asks for
  fresh card tests (not done here, to avoid making the assistant release re-run card tests).
- Whole unit suite, each file in its own process: 17 failures, all among the 51 known pre-existing ones in
  `harness/known_failures.txt`; 0 new.
- Live data: `cycle --from-server` reads the week's feedback and misheard pairs from the server with the read-only
  `ANALYSIS_API_KEY` (the laptop database is stale). Not run yet (no server access from this build).
