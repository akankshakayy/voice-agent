# Grounded extraction (18 Dec 2026)

The 17 Dec check ([EXTRACTION_CHECK.md](EXTRACTION_CHECK.md)) found that 78% of extracted use cases claimed something
the transcript does not say: mostly an RM action or promise nobody made. Fix: `finetune/ground.py`.

## How it works

The use cases already found in a call keep their index and tree place, so the reviewed tree, ops decisions and the
frozen split stay valid. For each call:

1. **Pass A** (Opus, Claude CLI on the laptop) rewrites summary, details, RM actions and outcome as single-fact
   claims, each citing transcript line numbers. Values are recorded as heard; "unclear" only when the words cannot be
   made out; no detail is listed that nobody gave; who said what is read from the words (Hindi verb gender, "मुझे")
   when the speaker labels look swapped.
2. **Code** drops any claim that cites no line or a line that does not exist.
3. **Pass B** (a separate Opus call) checks each claim against only its cited lines (plus one line around):
   supported, partly (cut down to what the lines say) or unsupported (removed).
4. The dataset annotation (`finetune/build_dataset.py`) gets the same rules: resolution time only when said,
   next-step notes written as advice, never as something that happened.

Output: `data/finetune/grounded/` (not in git: real call text). `python -m finetune.ground swap` moves it into
the live paths and keeps the ungrounded v1 in `data/finetune/v1_ungrounded/`.

## Before / after on the same 20 calls

| Check (same 20 calls, same blind Opus checker) | Before (v1) | After (grounded) |
|---|---|---|
| invents something | 18/23 (78%) | 8/23 (35%) |
| placement ok | 22/23 (96%) | 19/23 (83%) |
| details ok | 20/23 (87%) | 19/23 (83%) |
| end step ok | 19/23 (83%) | 17/23 (74%) |
| invented claims, total | 32 | 14 |
| calls with a missed use case | 3/20 | 6/20 |
| verdict good | 5 | 6 |

Grounding pass on these 20 calls: 291 claims written with line citations; 262 supported, 26 cut down to what the lines say, 3 removed (0 cited no line); 0 missed use cases added, 0 use cases marked as not in the call.

The first grounding pilot had two faults, fixed before this run: pass B's answers came back under renamed ids
(every claim of 3 calls was dropped as unchecked), and pass A wrote "unclear" for values that could be heard
("details ok" fell to 39%).

What is left of the 14 invented claims: about 5 are next-step advice in the dataset note ("then check the access
works"), which is a recommendation by design; most others are calls where it is unclear who said a line.
Placement and end step dip slightly because the checker now reads literal summaries and catches weak tree
placements that grounding does not move (grounding never changes where a call sits in the tree). Missed use cases
are not added by this pass (0 added); that stays an open item for the recording analyst.

## Full run

All 491 calls are being grounded in the background (`data/logs/ground_all.log`); then the swap, cards
regenerated and dataset v2 rebuilt. Results are added here when done.
