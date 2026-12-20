# Grounding check, severity-graded (20 Dec 2026)

60 calls (the 20 of the earlier checks + 40 more, seed+1). Every claim of the extraction is numbered; a separate Opus checker reads the transcript 3 times per call and grades each problem invented / uncertain reading / omission; a claim counts when at least 2 of 3 runs agree. **Only 'invented' counts toward the target (under 10% of use cases).** 'Any flag' is the old way of counting, shown next to it. `evals/grounding_check.py`; per-call results are local only (real call text).

| Version | Calls | Use cases invent (majority, 'invented' only) | Same, the 20 old calls | Any flag (old way of counting) | Old checker, 20 calls | Invented claims / all claims | Without the free-text note | Placement ok | Details ok | End step ok | Calls with a missed use case |
|---|---|---|---|---|---|---|---|---|---|---|---|
| v1 | 60 | **31/65 (48%)** | 11/23 (48%) | 63/65 (97%) | 78% (18/23) | 43/933 | 20/65 (31%) | 62/65 (95%) | 61/65 (94%) | 54/65 (83%) | 4/60 |
| r1 | 60 | **8/65 (12%)** | 2/23 (9%) | 58/65 (89%) | 35% (8/23) | 10/1282 | 4/65 (6%) | 65/65 (100%) | 63/65 (97%) | 57/65 (88%) | 2/60 |
| r2 | 60 | **5/65 (8%)** | 2/23 (9%) | 56/65 (86%) | 48% (11/23) | 5/1271 | 1/65 (2%) | 64/65 (98%) | 63/65 (97%) | 53/65 (82%) | 1/60 |
| r3 | 60 | **3/65 (5%)** | 2/23 (9%) | 52/65 (80%) | - | 3/1098 | 3/65 (5%) | 65/65 (100%) | 63/65 (97%) | 51/65 (78%) | 1/60 |

Invented claims by kind (majority):

| Version | summary | detail | rm_action | outcome | note | to_collect |
|---|---|---|---|---|---|---|
| v1 | 2 | 0 | 2 | 2 | 22 | 15 |
| r1 | 0 | 0 | 0 | 0 | 6 | 4 |
| r2 | 0 | 0 | 0 | 0 | 4 | 1 |
| r3 | 0 | 0 | 0 | 0 | 0 | 3 |

## Calibration spot check: 10 'invented' flags

Ids only here; the claims, the checker's reasons and the transcript lines are in the local file `data/finetune/grounding_check/spot_check.md`.

| # | Version | Call.use case | Claim id | Kind |
|---|---|---|---|---|
| 1 | r3 | 1013.0 | C0.3 | to_collect |
| 2 | r3 | 519.0 | C0.1 | to_collect |
| 3 | r3 | 806.0 | C0.3 | to_collect |
| 4 | r2 | 483.1 | N1 | note |
| 5 | r2 | 495.0 | C0.3 | to_collect |
| 6 | r2 | 631.0 | N0 | note |
| 7 | r2 | 475.0 | N0 | note |
| 8 | r2 | 523.0 | N0 | note |
| 9 | r1 | 475.0 | C0.4 | to_collect |
| 10 | r1 | 483.1 | N1 | note |

## How this checker was calibrated (20 Dec 2026)

The first rubric gave **0% invented for every version, including the ungrounded v1** (the old checker: 78%). In 180 runs on v1 it said "invented" 4 times and never twice for the same claim. It wrote reasons such as "Nobody mentions a screenshot" and still graded them `uncertain_reading`, and it never flagged advice that named an unmentioned cause ("check the scanner RD service/driver" when only a restart was said). It could not tell v1 from r3, so it was useless as a gate.

Rubric v2 (the table above): if the reason would be "nobody says X", the claim is invented, even as a likely guess. Advice is invented when it presumes an unsaid fact or names an unmentioned cause, component or fix as what the call is about. `uncertain_reading` is kept for words that are in the transcript but garbled, speaker mix-ups and mild generalisations. Rubric v1 results are kept locally in `data/finetune/grounding_check/`, v2 in `grounding_check_v2/`.

Caveats:
- The rubric's examples (screenshot, login, scanner driver) come from v1 calls in this same sample. That can help v1's count; it does not help the grounded versions.
- v2 is on the strict side for advice items. Round 3's three flags are all `to_collect` items and are borderline on a read ("whether login works after restart" when nobody said login; "screenshot of report or proof of deposit"; "biometric device model" after a garbled 'बायो').
- "End step ok" is 88% for r1 and 78% for r3. Of the 6 use cases where the verdict flipped, 5 kept the same next_action in both versions, so the flip is checker variance (r3 also no longer carries the note that justified the step). Only 635.0 changed its step (inform_only -> check_and_call_back).

Result: round 3 (no free-text note; details to collect cite-or-drop) meets the target: **3/65 use cases (5%)** invent under majority vote, from 48% before grounding.
