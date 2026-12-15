# Brain A/B test: Claude CLI vs Groq (12 Dec 2026)

Step 10 of the demo plan. 5 test calls per use case per brain, same test CSP lines every time (TST01001 for A,
TST01002 for B, TST01003 for C, TST01012 for D), alternating brain call by call so both saw the same network.
Scripted Hinglish caller turns (`evals/brain_speed.py`), through the real agent, with the call notes written at the
end of each call. Data: `data/ab/ab_test.json`; table: `python -m evals.ab_report data/ab/ab_test.json`.

**The Groq side could not be measured.** Every Groq turn (45 of 45) hit Groq's free daily token limit and fell back
to the rules engine: both models were at 199,183 / 198,592 of 200,000 tokens. Forty minutes before the test both had
budget; the live server's recordings review (release r0180, still running the old code) used it up again. So the
right-hand column below is what a call looks like **when Groq runs out mid-demo**: the rules engine answering.

| | Claude CLI (Haiku, session mode) | "Groq" (actually: Groq out of tokens → rules) |
|---|---|---|
| Calls / turns | 20 / 57 | 20 / 45 |
| Use case right | 20/20 | 20/20 |
| Details right | 20/20 | 10/20 |
| Open items right | 20/20 | 20/20 |
| Call notes: key facts present | 100% | 64% |
| Turn time, median (brain + server) | 2.0 s | 0.3 s |
| Turn time, worst | 4.1 s | 3.6 s |
| Turns that fell back to rules | 0 | 45 (all) |
| Call notes written in (median) | 4.7 s | 0.5 s |
| Notes that fell back to the call record | 0 | 19 |

Per use case (use case · details · open items right; median / worst turn):

| Use case | Claude CLI | Rules (Groq out of tokens) |
|---|---|---|
| A · wallet withdrawal not reached bank | 5/5 · 5/5 · 5/5; 1.9 s / 3.5 s | 5/5 · 0/5 · 5/5; 0.3 s / 1.6 s |
| B · AePS debited, withdrawal failed | 5/5 · 5/5 · 5/5; 2.5 s / 4.1 s | 5/5 · 5/5 · 5/5; 0.3 s / 3.6 s |
| C · follow-up on a pending request | 5/5 · 5/5 · 5/5; 1.6 s / 3.4 s | 5/5 · 0/5 · 5/5; 0.4 s / 3.6 s |
| D · outbound slab target reminder | 5/5 · 5/5 · 5/5; 2.1 s / 2.9 s | 5/5 · 5/5 · 5/5; 1.5 s / 3.5 s |

Rules misses: in A it never captures the request time from "Subah 11 baje daali thi, 25000 rupaye ki" when the
amount comes in the same sentence; in C it reads the ticket status but never names the agreement request.

"Details right" means: A amount, request time and wallet-debited; B transaction ID, amount and bank; C the agent
names the pending agreement request or its ticket; D the commitment (schemes) is an open item. "Open items right":
a raised ticket is an RM item; D's commitment is a CSP item with its date. "Key facts present" is the share of the
call's facts (amount, time, IDs, ticket, commitment, date) found in the written notes.

## Earlier measurements the same day (Claude CLI setups, A-C)

| Setup | Turns | Median | Worst | Right |
|---|---|---|---|---|
| `claude -p` with full start-up per turn | 9 | 4.0 s | 7.8 s | 3/3 |
| Lean per-turn CLI, Haiku | 9 | 4.7 s | 11.9 s | 3/3 |
| Session mode, Haiku (thinking still on) | 17 | 3.3 s | 4.8 s | 6/6 |
| Session mode, Sonnet (thinking still on) | 15 | 2.6 s | 7.1 s | 6/6 |
| Session mode, Haiku, thinking off | 9 | 2.3 s | 4.5 s | 3/3 |
| Session mode, Sonnet, thinking off | 8 | 2.2 s | 4.5 s | 3/3 |
| **Session mode, Haiku, thinking off, A-D (this A/B)** | 57 | **2.0 s** | **4.1 s** | 20/20 |

New playbook (full tree, direction-split) vs the old 43-call one, alternating calls: median 3.21 s vs 3.27 s, worst
4.67 s vs 4.82 s, both 6/6: the larger tree did not slow replies (the inbound prompt is only 71 characters longer).

## Caller stops → agent speaks (step 6)

Not measured cleanly: the laptop's network lost 20-60% of packets for most of the afternoon (DNS failures, Edge voice
up to 14 s, speech-to-text up to 15 s). From the parts measured on a good connection:

| Stage | Typical | Notes |
|---|---|---|
| Silence wait | 0.8 s | console setting (was 1.2 s) |
| Speech to text (Groq Whisper) | 0.4-0.9 s | 1.5-15 s on the bad network |
| Brain (Claude CLI) | 2.0 s median, 4.1 s worst | this A/B |
| First sound of the reply | ~0 s when the reply opens with a ready acknowledgement; 0.9-1.3 s otherwise | Edge voice, 6-11 s outliers on a bad network |
| **Total** | **about 3.2-3.7 s median** | target 3 s: not yet met |

## Recommendation

**Run the demo on the Claude CLI brain, from the laptop.** It got every use case, detail and open item right in 20 of
20 calls, its notes carried every key fact, and its median turn is 2.0 s (worst 4.1 s) with no fall-backs.

Groq is **not a safe backup today**: one agent turn sends about 4,000 tokens, so the free tier's 200,000 tokens per
model per day is about 50 turns, shared with every key in the organization, and the live review backlog spends it
first. Until the new release is deployed (reviews then use only gpt-oss-20b) and the budget has had a day to recover,
the "Groq" brain is effectively the rules engine, which still gets every use case right but misses details in A and
C. Rerun this A/B for Groq after the deploy, on a stable network:

```bash
.venv/bin/python -m evals.brain_speed --variants session:haiku,groq --cases A,B,C,D --runs 5 --interleave --out data/ab/ab_test2.json
.venv/bin/python -m evals.ab_report data/ab/ab_test2.json
```

To get under 3 s: the brain is now most of the time. Options in order of effort: try the 0.6 s silence wait with real
speakers; stream the reply from the CLI (`--include-partial-messages`) and start the voice on the first sentence
before the JSON is complete; shorten the per-turn prompt (the playbook is ~1,600 tokens of every turn).

## Rerun with the rebuilt playbook (15 Dec 2026)

The playbook (`app/playbook_inbound.md`, `app/playbook_outbound.md`) was rebuilt from the full use-case tree:
202 call parts from 178 calls (113 inbound -> 20 call types, 89 outbound -> 5 call types), up from 86 parts / 66 calls.
`finetune/build_playbook.py` had been reading only the November learning set (66 calls), so it now reads the
491-call extraction (`data/finetune/extracted/`). Size: inbound 6,280 -> 6,597 chars, outbound 6,691 -> 5,226 chars.

Same 20 scripted calls, Claude CLI only (Groq not run: its quota is shared with live), on a scratch copy of the DB.
Data: `data/ab/ab_playbook_1215.json`.

| | 12 Dec playbook | 15 Dec playbook |
|---|---|---|
| Use case / details / open items right | 20/20 · 20/20 · 20/20 | 20/20 · 20/20 · 20/20 |
| Notes: key facts present | 100% | 100% |
| Turn time, median / worst | 2.0 s / 4.1 s | 1.8 s / 4.6 s |
| Notes written in (median) | 4.7 s | 3.3 s |
| Fallbacks to rules | 0 | 0 |

No slowdown and no regression. These four scripted cases were already at 20/20, so they cannot show a gain:
measuring whether the new playbook helps needs the real-call scorecard (`data/finetune/real_cases.csv`) or new
scripted cases from the call types added (settlement account, withdrawal limit, pending documents push-back).
