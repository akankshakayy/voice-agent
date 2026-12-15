# Recordings review: which model (15 Dec 2026)

The same new review prompt (branch `review-use-cases`, 9f28f5b) on the same 30 sampled RM calls, judged by the same
Opus judge against the transcript and the Opus extraction (`finetune/compare_review.py`). Runner with per-request
reliability: `finetune/review_models.py` (on the branch). Data: `data/finetune/review_compare/<variant>/`.

| | Live today (gpt-oss-20b, old prompt) | Gemini 3.8 Flash | Gemma 4 31B | Sarvam 105B |
|---|---|---|---|---|
| Calls judged | 30 | 26 (4 failed or quota) | 29 (1 failed) | 30 |
| Summary accurate / partly / wrong | 11 / 18 / 1 | **16 / 10 / 0** | **18 / 11 / 0** | 8 / 13 / 9 |
| Empty summaries | – | 0 | 0 | **10** |
| is_csp_call wrong | 4 | 1 | 1 | 4 |
| Issue type fits / partly / wrong | 12 / 11 / 7 | **15 / 9 / 2** | 11 / 17 / 1 | 6 / 10 / 14 |
| Mean severity (0-3, lower is better) | 0.97 | **0.73** | 0.83 | 1.13 |
| Calls that needed a retry | – | 3 of 12 run today | 17 of 30 | 1 of 30 |
| Errors seen | – | 9× 503 high demand, 2× broken JSON, 1× timeout, 1× daily quota | 27× 503 high demand, 8× connection error | 1× broken JSON |
| Time per call (median, incl. retries) | – | 192 s | 124 s | 1 s |
| Tokens in / out (mean) | – | 4,959 / 5,156 (thinking) | 4,871 / 2,697 | 4,918 / 351 |
| Cost per call | Groq free tier | $0 free tier; ~$0.023 paid (intro $0.75 / $3.75 per M) | $0 (free on the Gemini API) | ~$0.0007 (intro ₹10 / ₹25 per M; Sarvam's pages conflict) |

Notes
- Flash: 17 of its 26 reviews were run on 14 Dec, 9 today; today's 12 requests are its reliability sample. Free daily
  quota ran out after about 20 requests: too small for live volume without the paid tier.
- Gemma 4 does not do function calling on this key (503 or 403 with tools), so it gets the same prompt with the
  schema written into the text.
- Gemma's first run sent no key: the laptop shell has an empty GEMINI_API_KEY, which stops load_dotenv; those 403s are
  not counted above.
- Sarvam left 10 summaries empty; asked again for one of them it answered, so it is inconsistent, not unable.

Reading: Flash and Gemma are both clearly better than live and than Sarvam (no wrong summaries). Flash fits the issue
type best; Gemma is free but slow and often busy. Sarvam is fast, reliable and cheap but the weakest reviewer.
