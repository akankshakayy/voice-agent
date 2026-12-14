# Recordings page: use cases from real calls instead of one fixed issue type

Branch `review-use-cases`, 14 Dec 2026. **Not deployed.**

## Why

A check of 30 live reviews (gpt-oss-20b, written 19–23 Nov) against the Opus extraction of the same calls
(`finetune/compare_review.py`, Opus judge) found:

| 30 calls | Count |
|---|---|
| Summary accurate / partly / wrong | 11 / 18 / 1 |
| Issue type fits / partly / wrong | 12 / 11 / 7 |
| No type in the 14-type list fits | 9 |
| is_csp_call wrong | 4 (2 real calls marked "not a CSP call") |

The review forced one of the agent's fixed issue types, and its prompt described CSP work as DMT/AePS/BBPS/recharge.
Real calls are mostly slab targets, wallet and settlement, service access, failed customer transactions, devices and
documents.

## What changed

- **Use cases from the tree.** `app/use_case_tree.json` (from `finetune/export_app_tree.py`: labels and descriptions
  only) holds the reviewed tree from real RM calls plus its proposed branches. The review lists every matter of a
  call and places each at any depth by a short code ("2.1.3"); if nothing fits it proposes a branch with a short
  label. `app/use_cases.py` checks and stores them in `recordings.use_cases_json`. No forced single type: new
  reviews leave `intent` empty. The voice agent's own categories (`app/taxonomy.py`) are unchanged.
- **Review prompt rewritten** (`recordings._review_prompt`) from what real calls are about. Summaries and
  rm_handling say only what is in the transcript, never an invented RM action, promise or follow-up ("RM's
  response unclear" when unclear); same rule added to the detailed summary (`report.SUMMARY_RULES`).
- **is_csp_call** is false only for a wrong number, voicemail/IVR, a personal call or no real conversation. A
  hard-to-read transcript stays true, with the problem in the new `recordings.quality_note`.
- **Opus extraction on the page.** `finetune/export_extraction.py` writes
  `data/finetune/extraction_import.json` (call summary + use cases as placed in the tree; not in git). An admin
  uploads it on the recordings page ("Opus analysis"); it is stored in `recordings.extraction_json` and shown
  instead of the quick review for those calls.
- **Page** (`static/recordings.html`): use-case chips in the list and the call drawer instead of the issue type, a
  "Use cases" section with full paths, the source and the transcript note, and a filter by use case. Older
  recordings keep showing their old issue type.
- New columns (`use_cases_json`, `quality_note`, `extraction_json`) are added on start-up (`app/db.py`).

## Model

gpt-oss-20b on Groq is too weak for this. The review runs on the Gemini chain once `GEMINI_API_KEY`,
`GEMINI_FLASH_MODEL` (tested: `gemini-3.8-flash`) are set on live. Free quota for that model ran out after about
20 requests on 14 Dec; check the daily allowance against the number of RM recordings a day before switching.

## Before / after (same calls, Opus judge)

First 17 of the 30 calls (all Whisper transcripts); the other 13 wait for Gemini's daily quota (15 Dec 13:31 IST).

| 17 calls | Live (gpt-oss-20b) | New prompt (gemini-3.8-flash) |
|---|---|---|
| Summary accurate / partly / wrong | 5 / 12 / 0 | 9 / 8 / 0 |
| Type or use cases fit / partly / wrong | 9 / 5 / 3 | 11 / 5 / 1 |
| is_csp_call wrong | 3 | 1 |
| Mean severity (0–3) | 0.82 | 0.71 |

Per call: 5 better, 3 worse, 9 the same. Not yet "clearly better": decide after all 30.
