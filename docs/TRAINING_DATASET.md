# Training dataset for the agent

**Updated:** 14 Dec 2026 13:50, by `finetune/build_dataset.py` (rebuilt after every extraction batch by `finetune/run_batches.py`). The data itself is in `data/finetune/dataset/` and is **not in git**: it holds real call text (masked).

## What is in it

| File (data/finetune/dataset/) | What | Count |
|---|---|---|
| `train.jsonl` | Chat-format fine-tuning examples: system, earlier turns of the same use case, the CSP's words (user) → what the RM said next (assistant); `meta` has the tree branch, details, next action, priority, resolution time | 287 |
| `scorecard_draft.jsonl` / `.csv` | Test cases: real openings and follow-up turns with the expected branch, details and next action. **DRAFT** until a person reviews them | 507 (180 openings) |
| `use_case_cards.json` | Per branch: details to collect, right next action, priority, resolution time (majority over its calls, with the votes) | 86 branches |
| `review.md` | Readable copy for a person to check, up to 3 calls per branch | – |
| `calls/<id>.json` | Per-call annotation cache (one Claude CLI pass per call) | 337 of 337 extracted calls |

## Examples per use case

| Use case | Instances | Calls | Turn pairs | Good pairs (in train.jsonl) |
|---|---|---|---|---|
| Social scheme slab targets | 49 | 49 | 101 | 73 |
| Onboarding and compliance documents | 36 | 34 | 69 | 38 |
| Wallet, settlement and limits | 36 | 36 | 100 | 54 |
| General RM support and coordination | 28 | 28 | 48 | 29 |
| ID, login and service access | 24 | 23 | 53 | 30 |
| Failed customer transactions | 16 | 16 | 64 | 34 |
| Devices and terminals | 15 | 14 | 40 | 20 |
| Account opening and enrolment process | 8 | 8 | 23 | 7 |
| Reports and commission | 2 | 2 | 4 | 2 |
| Agent activity monitoring | 1 | 1 | 1 | 0 |
| Credit facility | 1 | 1 | 2 | 0 |
| Internal staff coordination | 1 | 1 | 0 | 0 |
| Marketing material | 1 | 1 | 0 | 0 |
| Territory conflict with nearby agents | 1 | 1 | 1 | 0 |
| Training | 1 | 1 | 1 | 0 |

Turn pairs a reviewer-model judged not good (vague, wrong, incomplete reply) stay in the scorecard as context but are left out of `train.jsonl`: 220.

## How it was built

1. RM recordings with at least 5 s of speech, Sarvam transcripts first (`finetune/run_batches.py`).
2. `finetune/extract_calls.py`: Claude CLI (Opus) lists each call's use cases, details, RM actions, outcome and the transcript lines, in its own words.
3. `finetune/place_into_tree.py`: each new use case goes into the reviewed tree ([USE_CASE_TREE.md](USE_CASE_TREE.md)) or a *proposed* branch.
4. `finetune/build_dataset.py`: one Claude CLI pass per call over the transcript and its use cases returns the CSP → RM turn pairs (names → [NAME], places → [PLACE], numbers stay masked), whether each RM reply is good, the opening, the details a good RM collects, the next action (fixed list: resolve_on_call, check_and_call_back, raise_ticket, escalate, guide_csp, inform_only, redirect_to_distributor, get_commitment, no_action), priority and resolution time. Names known to the recordings (RM and CSP names) are masked again in code.
5. Assembly into the files above. Everything runs on the user's Claude CLI login, no API key.

## Needs a person's check

- Every scorecard case (status DRAFT): expected branch, details and next action are the model's labels.
- Masking: spot-check `review.md` for names or places the model missed.
- "Good reply" judgments: a reply marked good is training target text.
- Proposed branches in the tree (their examples are in the dataset, flagged `proposed: true`).
- Priority and resolution time where calls disagree (votes in `use_case_cards.json`).

## What is missing

- Branches with fewer than 3 good turn pairs (too thin to train on): Account opening and enrolment process > Enrolment without customer consent > general (proposed), Account opening and enrolment process > Scheme enrolment failing > general (proposed), Agent activity monitoring > Inactive agents flagged > general (proposed), Credit facility > Credit limit enquiry > Not eligible due to inactive ID (proposed), Devices and terminals > Device installation help > general (proposed), Devices and terminals > Device or terminal mapping > Follow-up on pending mapping, Devices and terminals > Software on CSP computer > general (proposed), Devices and terminals > Terminal subscription expired > general (proposed), Failed customer transactions > Customer debited, money not received > Ticket shows cleared, proof needed (proposed), Failed customer transactions > Failed transaction amount not returned to wallet > general (proposed), Failed customer transactions > Transactions failing on portal > CSP insists backend issue (proposed), Failed customer transactions > Wrongful debit needing reversal > Handler unavailable (proposed), General RM support and coordination > Connect on WhatsApp for details > general (proposed), General RM support and coordination > Loan lead status > Lead creation failing (proposed), General RM support and coordination > Loan lead status > general, General RM support and coordination > Meeting announcement > general, General RM support and coordination > Processing timings not communicated > general (proposed), General RM support and coordination > Redirected to distributor for documents > general (proposed), General RM support and coordination > Support availability complaint > Usual contact unreachable (proposed), General RM support and coordination > Support availability complaint > general, General RM support and coordination > Support channel complaint > Cumbersome WhatsApp support process (proposed), General RM support and coordination > Unclear issue reported > general (proposed), ID, login and service access > Blocking retailers for unpaid dues > general (proposed), ID, login and service access > Login block warning for missed biometric login > CSP away from device (proposed), ID, login and service access > Login credentials creation and sharing > general (proposed), ID, login and service access > Transaction password reset > general (proposed), ID, login and service access > Transactions blocked on CSP ID > Redirected to distributor, ID, login and service access > Unable to log in > After account details changed (proposed), ID, login and service access > Unable to log in > Awaiting tech team on raised ticket (proposed), ID, login and service access > Unable to log in > Biometric prompt at login (proposed), ID, login and service access > Unable to log in > Server issue suspected (proposed), Internal staff coordination > Office attendance instruction > general (proposed), Marketing material > Banner customisation > Adding CSP name (proposed), Onboarding and compliance documents > Company documents for bank branch > general (proposed), Onboarding and compliance documents > Pending ID creation > general, Reports and commission > Commission not received > general (proposed), Reports and commission > Report figures mismatch > general (proposed), Social scheme slab targets > CSP asks RM to review slab > general (proposed), Social scheme slab targets > CSP objects to slab target > general (proposed), Social scheme slab targets > CSP struggles to find customers > Customer camp suggestion, Social scheme slab targets > Internal target planning among staff > Per-CSP target allocation sheet (proposed), Social scheme slab targets > Internal target planning among staff > Written warning to underperforming CSPs (proposed), Social scheme slab targets > Plain slab reminder > general (proposed), Territory conflict with nearby agents > Another agent placed near the CSP > Branch not removing the other agent (proposed), Training > Bank training session attendance > general (proposed), Wallet, settlement and limits > Deduction status check > general (proposed), Wallet, settlement and limits > Settlement OTP not received > general (proposed), Wallet, settlement and limits > Unexplained wallet deduction > general (proposed), Wallet, settlement and limits > Unspecified settlement matter > general (proposed).
- Recordings transcribed only by the older Whisper model are noisier; the Sarvam re-transcription of the rest is on the live server and is fetched once the read-only analysis key is live.
- Outbound calls are few; the RM's own speech dominates them, so CSP → RM pairs are short.
- No audio: the dataset is text only (speech-to-text output), so it trains the brain, not the voice.
