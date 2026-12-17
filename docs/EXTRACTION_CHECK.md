# Extraction quality check (17 Dec 2026)

20 random extracted calls (seed 20261217, real conversations with at least one use case), checked against their transcripts by a separate Opus pass (`evals/extraction_check.py`) that did not make the extraction. Per-call results with transcript lines are local only (`data/finetune/extraction_check/`, real call text).

| Check | Use cases | Share |
|---|---|---|
| placement ok | 22/23 | 96% |
| details ok | 20/23 | 87% |
| end step ok | 19/23 | 83% |
| summary invents something | 18/23 | 78% |
| calls with a use case the extraction missed | 3/20 | |

Verdicts: minor issues 18, good 5

## Problems found (no call text)

| Call.use case | Placement | Details | End step | Invented |
|---|---|---|---|---|
| 412.0 | ok | ok | ok | 2 claim(s) |
| 412.1 | ok | ok | wrong | 0 claim(s) |
| 418.0 | ok | issues | ok | 3 claim(s) |
| 436.0 | ok | ok | ok | 2 claim(s) |
| 461.0 | ok | ok | ok | 2 claim(s) |
| 475.0 | ok | ok | wrong | 2 claim(s) |
| 497.0 | ok | ok | ok | 1 claim(s) |
| 497.1 | ok | ok | wrong | 2 claim(s) |
| 703.1 | ok | ok | ok | 2 claim(s) |
| 716.0 | ok | ok | wrong | 3 claim(s) |
| 806.0 | ok | ok | ok | 2 claim(s) |
| 816.0 | ok | issues | ok | 0 claim(s) |
| 909.0 | ok | ok | ok | 1 claim(s) |
| 935.0 | ok | ok | ok | 1 claim(s) |
| 936.0 | ok | ok | ok | 2 claim(s) |
| 1013.0 | ok | issues | ok | 2 claim(s) |
| 1018.0 | ok | ok | ok | 2 claim(s) |
| 1024.0 | wrong | ok | ok | 1 claim(s) |
