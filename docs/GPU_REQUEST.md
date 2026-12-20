# Request: one 48 GB GPU for Eko Sahayak

**18 Dec 2026.** Sources: [SELF_HOSTING.md](SELF_HOSTING.md) (server check 15 Dec, CPU timing 17 Dec).

## The ask

One NVIDIA L40S (48 GB) GPU, bought or rented, so that Sahayak's AI runs on Eko's own machine. To try it first, we
can rent one for a month (about ₹55,000–75,000) before buying (about ₹7.5–10 lakh).

## Why: what we measured

Today the AI brain behind Sahayak runs on outside services (Claude on the developer's laptop for testing, plus free
tiers of Groq and Google for call reviews). That is fine for building, but not for a pilot:

- **The Claude login we use is for one person's own use.** Anthropic's terms do not allow running a product on it,
  so it cannot go on the server.
- **The free tiers have limits.** Groq allows about 2 agent replies a minute per model. When we hit the limit, call
  reviews stop for hours.
- **The live voice agent's brain gets only 100 requests a day.** Groq's free plan limits every chat model to 100
  requests a day per account (read from Groq's own response headers, 20 Dec 2026), and a call needs one request per
  reply: that is about **10-15 calls a day**, shared with everything else on the account. On 20 Dec the review
  fallback model had already used its whole day. A GPU has no daily limit.
- **Our server cannot run an AI model fast enough on its own.** It has no GPU. On 17 Dec we ran an open model
  (gpt-oss-20b) on its processors:

| | On our server today (no GPU) | What a call needs |
|---|---|---|
| One reply in a live call | **30–34 seconds** (9 minutes for the first reply, while the model loads) | under 2.5 seconds |
| Review of one recorded call | about 1.5 minutes for a short call; several minutes for a normal one | a few seconds |
| Effect on the server | load went from 12 to about 40 on 40 cores: the other services on it slowed down | no effect |

A caller will not wait 30 seconds for each answer, so the server as it is cannot run Sahayak.

## What one 48 GB GPU gives

- **Live replies in about 1–2 seconds** (estimated from the GPU's speed, not yet measured). That is fast enough for a
  real phone call.
- **A call review in about 20–35 seconds** instead of minutes, so all of a day's recordings can be reviewed the same
  day.
- **Room for a better model.** 48 GB holds a 20–30 billion-parameter open model (for example Gemma 4 31B or
  gpt-oss-20b) with room to spare. A 24 GB card fits only a squeezed version, which may lose quality.

## What it makes possible

1. **Our own model, no outside AI service.** Call audio and transcripts stay at Eko. Nothing goes to an outside AI
   company, and there are no usage limits or per-call charges.
2. **Training on our own calls.** We have built a training set from 491 real RM calls: 382 example exchanges, and
   cards for 48 use cases. A 48 GB GPU can fine-tune an open model on it in a few hours per run (estimated), so the
   model learns how Eko's RMs actually talk. Today we cannot do this at all.
3. **One setting to switch.** The app already points at a self-hosted model through one setting
   (`LLM_SELFHOST_URL`). Moving the brain and reviews onto the GPU needs no new code, only a quality check with our
   existing tests before switching.

## Options and rough prices (India, Dec 2026, before GST unless stated)

| Option | Cost | Good | Not so good |
|---|---|---|---|
| **A. Rent an L40S 48 GB in an Indian cloud** (E2E Networks, AceCloud, Yotta and others) | about ₹100–140 an hour on demand; about ₹55,000–75,000 a month on a monthly plan | start in days; try before buying; data stays in India | ongoing cost; call data sits with the cloud provider (Indian, under contract), not on our own machine |
| **B. Buy an L40S 48 GB** and add it to our server or a new one | about ₹7.5–10 lakh per card; IT must also check that our Dell R730 can power and cool it (it draws about 350 W), else a GPU server is needed | data stays fully at Eko; pays for itself in about a year against renting | 2–6 weeks to arrive; one-time spend |
| **C. Smaller 24 GB card (NVIDIA L4)** | rent about ₹40–75 an hour (about ₹26,000–32,000 a month); buy about ₹1–3 lakh | cheapest | fits the model only in a squeezed form: slower (about 1 minute a review) and quality must be re-checked; little room for training |

**Recommendation:** start with **A for one month**. In that month we measure live reply time, review time and answer
quality with our existing tests, and run the first training on our calls. If the numbers hold, buy (**B**), because a
card in daily use costs less to own than to rent after about a year.

Prices are reseller and cloud list prices found on 18 Dec 2026; they vary by vendor and change often. A formal quote
is needed before buying.
