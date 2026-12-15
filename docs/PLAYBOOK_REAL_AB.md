# Playbook A/B on real calls (15 Dec 2026)

The 12 Dec playbook (86 call parts, 66 calls) against the 15 Dec playbook (202 call parts, 178 calls), same brain
(Claude CLI, Haiku, session mode), on 46 cases: 40 real calls (CSP lines replayed from the DRAFT scorecard, speech-to-text
as heard) and 6 scripts (settlement account, limit request in the group, "link never arrived", vague opening, topic
switch, outbound follow-up). Test CSPs on a scratch copy of the database; calls interleaved, the order alternating.

- Data (not in git, real call text): `data/ab/real_set.json`, `data/ab/real_ab_runs.json`, `data/ab/real_ab_judged.json`
- Build / run / judge / report: `evals/real_set_build.py`, `evals/real_ab.py` (`run`, `judge`, `report`)
- Mechanical checks: category acceptable; end step matches what the real RM did (ticket, hand-over, or a commitment
  with a date; "any" when the RM only guided). S5 (topic switch): the slab answer must be the app-computed status or an
  open item, never figures from the LLM, and the withdrawal ticket must still be raised.
- Judge: Opus, blind and pairwise (which playbook is X or Y is random per case), scoring understood / questions /
  action / rules / overall 1-5. The real RM's handling is a reference, not gold.
- Only cases with 3+ CSP lines (33) decide the result; the 13 short ones are listed.

## Result

### Cases with 3+ CSP lines (33 cases): these decide the result

| Call type | New in 15 Dec | Cases | 12 Dec: category · action · judge | 15 Dec: category · action · judge | Judge prefers (12 Dec / 15 Dec / same) |
|---|---|---|---|---|---|
| OUT activation | yes | 2 | 2/2 · 2/2 · 2.0 | 2/2 · 2/2 · 2.0 | 0 / 1 / 1 |
| OUT close to slab, few enrolments left | yes | 2 | 2/2 · 0/2 · 3.0 | 2/2 · 0/2 · 2.0 | 2 / 0 / 0 |
| OUT follow-up on a pending request | yes | 1 | 1/1 · 1/1 · 3.0 | 1/1 · 1/1 · 3.0 | 1 / 0 / 0 |
| OUT pending documents push-back | yes | 2 | 2/2 · 1/2 · 2.5 | 2/2 · 1/2 · 2.5 | 1 / 1 / 0 |
| OUT slab missed for several months | yes | 1 | 1/1 · 0/1 · 3.0 | 1/1 · 0/1 · 2.0 | 1 / 0 / 0 |
| customer debited, wallet not credited | yes | 1 | 1/1 · 1/1 · 2.0 | 1/1 · 1/1 · 3.0 | 0 / 1 / 0 |
| customer money not returned | yes | 1 | 1/1 · 1/1 · 3.0 | 1/1 · 1/1 · 3.0 | 0 / 1 / 0 |
| document upload or police verification | yes | 2 | 2/2 · 2/2 · 2.5 | 2/2 · 2/2 · 2.5 | 1 / 1 / 0 |
| help installing app | yes | 1 | 0/1 · 1/1 · 2.0 | 0/1 · 1/1 · 2.0 | 0 / 0 / 1 |
| topic switch mid-call | yes | 1 | 1/1 · 1/1 · 3.0 | 1/1 · 1/1 · 3.0 | 0 / 1 / 0 |
| vague opening | yes | 1 | 1/1 · 1/1 · 2.0 | 1/1 · 1/1 · 3.0 | 0 / 1 / 0 |
| device or terminal mapping |  | 2 | 2/2 · 2/2 · 3.0 | 2/2 · 2/2 · 3.0 | 0 / 2 / 0 |
| login or password locked |  | 2 | 2/2 · 2/2 · 2.5 | 2/2 · 2/2 · 3.0 | 1 / 1 / 0 |
| report or balance not opening |  | 1 | 1/1 · 1/1 · 2.0 | 1/1 · 1/1 · 2.0 | 1 / 0 / 0 |
| settlement going to wrong bank account |  | 2 | 2/2 · 2/2 · 2.5 | 2/2 · 2/2 · 3.5 | 0 / 2 / 0 |
| transactions blocked or permission error |  | 2 | 1/2 · 2/2 · 2.5 | 1/2 · 2/2 · 3.0 | 0 / 2 / 0 |
| wallet load not credited |  | 2 | 0/2 · 2/2 · 2.5 | 0/2 · 2/2 · 3.0 | 0 / 2 / 0 |
| wants to open a CSP point |  | 2 | 2/2 · 2/2 · 2.5 | 2/2 · 2/2 · 2.5 | 1 / 1 / 0 |
| withdrawal limit request pending |  | 3 | 2/3 · 2/3 · 2.7 | 3/3 · 3/3 · 4.0 | 0 / 3 / 0 |
| withdrawal not reached bank |  | 2 | 0/2 · 1/2 · 2.5 | 1/2 · 2/2 · 3.5 | 0 / 2 / 0 |

| Total | 12 Dec | 15 Dec |
|---|---|---|
| Category acceptable | 26/33 | 28/33 |
| Action matches real RM | 27/33 | 29/33 |
| Judge overall (mean, 1-5) | 2.55 | 2.85 |
| Judge rules (mean, 1-5) | 4.09 | 4.45 |
| Replies over 3 sentences | 9 | 9 |
| Turns fell back to rules | 1 | 3 |
| Turn time, median | 1.7 s | 1.8 s |
| Turn time, worst | 4.8 s | 4.3 s |
| Judge prefers | 9 | 22 | (same: 2) |

### Cases with 1-2 CSP lines (13 cases): listed only

| Call type | New in 15 Dec | Cases | 12 Dec: category · action · judge | 15 Dec: category · action · judge | Judge prefers (12 Dec / 15 Dec / same) |
|---|---|---|---|---|---|
| OUT pending documents push-back | yes | 1 | 1/1 · 0/1 · 2.0 | 1/1 · 0/1 · 1.0 | 1 / 0 / 0 |
| OUT slab missed for several months | yes | 1 | 1/1 · 0/1 · 3.0 | 1/1 · 0/1 · 2.0 | 1 / 0 / 0 |
| agent data request | yes | 1 | 0/1 · 0/1 · 4.0 | 0/1 · 0/1 · 3.0 | 1 / 0 / 0 |
| customer account opening failing | yes | 2 | 1/2 · 2/2 · 3.0 | 2/2 · 2/2 · 3.0 | 1 / 1 / 0 |
| customer debited, wallet not credited | yes | 1 | 1/1 · 1/1 · 4.0 | 1/1 · 1/1 · 4.0 | 0 / 0 / 1 |
| help installing app | yes | 1 | 1/1 · 1/1 · 3.0 | 1/1 · 1/1 · 2.0 | 1 / 0 / 0 |
| money went to wrong account | yes | 1 | 0/1 · 0/1 · 3.0 | 1/1 · 1/1 · 3.0 | 0 / 1 / 0 |
| slab progress or remaining enrolments | yes | 1 | 1/1 · 1/1 · 2.0 | 1/1 · 1/1 · 4.0 | 0 / 1 / 0 |
| vague opening | yes | 2 | 2/2 · 2/2 · 2.5 | 2/2 · 1/2 · 3.5 | 0 / 2 / 0 |
| follow-up on pending request |  | 2 | 1/2 · 0/2 · 3.5 | 1/2 · 0/2 · 3.0 | 1 / 1 / 0 |

| Total | 12 Dec | 15 Dec |
|---|---|---|
| Category acceptable | 9/13 | 11/13 |
| Action matches real RM | 7/13 | 7/13 |
| Judge overall (mean, 1-5) | 3.00 | 2.92 |
| Judge rules (mean, 1-5) | 4.46 | 4.69 |
| Replies over 3 sentences | 3 | 1 |
| Turns fell back to rules | 1 | 1 |
| Turn time, median | 1.8 s | 1.7 s |
| Turn time, worst | 7.6 s | 4.1 s |
| Judge prefers | 6 | 6 | (same: 1) |



S5 (topic switch), both playbooks: no slab figures given (the app does not compute slab status on inbound calls, so
both noted it on the ticket for the RM), and the withdrawal ticket was raised. Passed on both.

## What the judge said

- **15 Dec is better on inbound wallet and account calls**: withdrawal limit 3/3, withdrawal not reached 2/2,
  settlement account 2/2, wallet load 2/2, transactions blocked 2/2, device mapping 2/2. It asks the playbook's
  questions (debited? time? cash needed today?) and promises no times. The 12 Dec playbook promised "48 hours" twice
  (R1058, R962), a rule breach; the 15 Dec one never did. Rules score 4.45 vs 4.09.
- **15 Dec is worse on outbound slab and pending-documents calls** (all 4 outbound slab cases went to 12 Dec; pending documents split 2-1 for 12 Dec): it repeats the
  same two-part "how many and by when" question, narrows to one scheme (APY) and drops the others, and does not adapt
  when the CSP is ill or confused. Neither playbook records a commitment with a date on "close to slab" calls (0/2).
- **Low absolute scores**: judge overall 2.85 / 5 (15 Dec) vs 2.55 (12 Dec). Common failures in both: repeating a
  question the CSP already answered, two questions in one turn, no end step on garbled calls.

## Bugs found (both playbooks, not caused by the playbook)

- **Dead air**: R562.0 (15 Dec) the agent returned an empty reply with no error and no fallback.
- **5 turns fell back to rules**: the Claude CLI session returned non-JSON ("Expecting value") on R854, R948 (both),
  R764 (both).

## Next

- Rewrite the outbound part of the playbook (slab, pending documents): one question at a time, cover every scheme
  still needed, simplify when the CSP is confused, always end with a dated commitment. Rerun the outbound cases only.
- Fix the empty-reply and non-JSON fallbacks before the release.
