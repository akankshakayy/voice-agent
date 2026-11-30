# Agent playbook from real RM calls (Phase 12, step 1)

Real fine-tuning of Claude is not possible through the Claude CLI, so the first way the agent learns from real
calls is through its instructions: a short **playbook** of how real RMs handle each type of CSP call.

## What it is

`app/playbook.md` is added to the agent's instructions on every turn, right after the category list. For each of
the agent's categories it lists the call types real CSPs raise, what real RMs asked (in order), what the agent should
do next, and the mistakes seen in real calls. It ends with lessons that apply to every call.

- Built from the **43 CSP-raised use cases** in the use-case tree (RM-initiated slab-target pushes and wrong
  numbers are left out: they are outbound work, not inbound support).
- 17 call types, about 6,200 characters (~1,500 tokens).
- No amounts, dates, IDs, names or places from real calls. It is committed and deployed with the app.
- `AGENT_PLAYBOOK=off` runs the agent without it, for comparison.

Rebuild after the learning set grows:

```bash
.venv/bin/python -m finetune.build_playbook          # Claude (Opus) via the CLI -> app/playbook.md
```

## Measuring it on real calls

`finetune/build_real_cases.py` turns the same CSP-raised use cases into scorecard cases: the CSP's own opening words
from the transcript, with the expected category labelled by Claude from the whole call's summary (marked DRAFT; to
be checked by a person). The file holds real transcript text, so it stays in `data/finetune/real_cases.csv`
(git-ignored).

```bash
.venv/bin/python -m finetune.build_real_cases
AGENT_PLAYBOOK=off .venv/bin/python -m evals.run --cases data/finetune/real_cases.csv --no-stt --no-tts
AGENT_PLAYBOOK=on  .venv/bin/python -m evals.run --cases data/finetune/real_cases.csv --no-stt --no-tts
```

## Results (30 Nov 2026, Claude CLI)

| | Written test cases (23): off | on | Real CSP openings (25): off | on |
|---|---|---|---|---|
| Issue type correct | 89.5% | 89.5% | 32% | 28% |
| Next action correct | 100% | 94.4% | 100% | 96% |
| Details correct | 94.4% | 94.4% | – | – |
| Turns where the CLI timed out (rules answered) | 4 | 5 | 10 | 12 |

**No measurable gain yet, and no clear loss.** The differences are one case each, and they are swamped by the CLI
timing out (over 20 s) on up to half the turns, when the offline rules engine answers instead. Every miss on the
written cases came from those timeouts; when Claude answers, it gets them right.

On real openings most misses are `unknown`: the CSP's first words were vague ("limit कटा हुआ है, पैसा आया नहीं"),
and the agent asks a clarifying question, which the scorecard counts as wrong. Real calls also land mostly in
`general_query` (withdrawals, settlements, limits), which suggests the agent needs categories for wallet withdrawal /
settlement rather than better instructions.

The timeouts must be fixed before any instruction change can be measured.

## Next

1. A person checks the DRAFT labels in `real_cases.csv` (and the 18 openings dropped as too vague).
2. Transcribe the remaining calls once Sarvam has credits, rebuild the learning set, playbook and real cases.
3. Scorecard follow-up questions too, not only the first reply: that is where the playbook should help most.
4. Real fine-tuning (an open model) only if the instruction route stops improving.
