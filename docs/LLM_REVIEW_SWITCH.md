# Recording review: open models only, retried later, never done empty

**Branch:** `review-use-cases`, for the next release (with the 15 Dec playbook). Decided 15 Dec 2026.

## What runs

Everything in the product runs on open-weight models. For the review and summary of each RM call recording:

| Step | Model | Where |
|---|---|---|
| 1 | **Gemma 4 31B** (open weights) | Google's Gemini API, free tier (`gemini:gemma-4-31b-it`) |
| 2 | **gpt-oss-20b** (open weights) | Groq, free tier (`groq`, model from `REVIEW_GROQ_MODEL`) |

Setting on the server: `RECORDINGS_LLM_CHAIN=gemini:gemma-4-31b-it,groq` and a `GEMINI_API_KEY` secret.

Why Gemma 4: on the same 30 calls and the same blind Opus judge it wrote the most accurate summaries
(18 accurate / 11 partly / 0 wrong, against 11/18/1 for today's gpt-oss-20b) and fewer wrong issue types (1 vs 7).
See docs/REVIEW_MODEL_COMPARE.md. Gemini Flash (paid, not open) and Sarvam 105B (10 empty reviews) are out.

## How a review is tried

1. Gemma is asked once. Gemma on the Gemini API rejects function calling, so the answer's JSON shape is given in the
   prompt instead (no wasted request).
2. A busy model ("high demand" 503s, connection drops, timeouts, broken JSON) is retried 3 more times, after 20,
   60 and 120 s (`LLM_RETRIES`). Gemma needed retries on 17 of 30 calls in the comparison, but 29 of 30 came through.
3. An answer with an empty summary, or without `is_csp_call`, is not accepted: it counts as a failed try.
4. Then gpt-oss-20b on Groq writes the review.
5. If no model gives a usable review, the recording **stays `new`** with "Review not written yet" and is tried again
   later: after 30 min, then 1 h, 2 h ... at most 6 h apart, up to 12 tries (`REVIEW_RETRY_S`, `REVIEW_MAX_TRIES`
   in app/recordings.py). It is never marked done with an empty review.
6. When every model's daily quota is used up, the queue pauses until the first reset (as before); nothing counts as
   a failed try.

## What is stored

- `recordings.model`: which model wrote the review, e.g. `gemini:gemma-4-31b-it` or `openai/gpt-oss-20b`.
- `timing_json.review_tries`: every try, in order, with model, error (if any), and seconds, so slow or flaky
  models show up in the data.

## Self-hosting later: one setting

The same model can move to our own server running Ollama or vLLM (both speak the OpenAI API):

```
LLM_SELFHOST_URL=http://<gpu host>:11434/v1      # Ollama; vLLM is usually :8000/v1
LLM_SELFHOST_KEY=...                             # only if the endpoint wants one
RECORDINGS_LLM_CHAIN=openai:gemma4:31b,groq      # openai:<model name as the server knows it>
```

The provider tries function calling first and falls back to the JSON-in-prompt way if the server does not support
it. What hardware this needs: docs/SELF_HOSTING.md (on main).

## Tests

tests/test_llm_chain.py: Gemma asked without tools; 503s retried 3 times then Groq writes it; an empty summary moves
to the next model; a recording with no usable review stays `new` with a next try in 30 min; no review model at all
is not done; the self-hosted endpoint is one setting.
