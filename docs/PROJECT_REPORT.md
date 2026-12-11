# Eko Sahayak — Full Project Report

**As of 11 December 2026.** Live at https://indev.eko.in/rm-voice-agent (release r0176, commit 2291ce7).
Code: private GitHub repo `akankshakayy/voice-agent`, branch `main` (about 240 commits since 22 Oct 2026).

This report is written so that another assistant (or a new teammate) can understand the whole project from scratch
and guide the next steps. It covers what Sahayak is, how it is built, everything done so far, where it stands today,
what is broken or blocked, and what comes next. A shorter, management-facing plan lives in `docs/PROJECT_PLAN.md`
(last updated 20 Nov; this report supersedes it where they differ).

---

## 1. What the project is

**Eko** runs a network of **CSPs** (Customer Service Points): shopkeepers who offer Eko's financial services to the
public: money transfer (DMT), Aadhaar cash withdrawal (AePS), bill payments (BBPS), recharges, and enrolment into
government schemes (PMJDY bank accounts, PMJJBY/PMSBY insurance, APY pension). Each CSP is looked after by an Eko
**Relationship Manager (RM)**, who spends most of the day on the phone with CSPs. Many of those calls are about the
same handful of problems: a failed transfer, a withdrawal not settled, commission, the monthly "slab" target, KYC,
app trouble.

**Sahayak** ("helper") has two halves:

1. **A voice agent** that can take these CSP calls in Hindi, English or Hinglish: it works out the problem, collects
   the details (amount, transaction ID, date, bank), answers what it can, raises a ticket with a priority and promised
   resolution time, reports the status of an earlier complaint, or hands the call to the RM (when the CSP asks, is
   angry, mentions fraud, or the agent can't understand).
2. **A recordings pipeline** that collects real RM–CSP call recordings from the RMs' Eko-issued work phones,
   transcribes them, hides personal numbers, labels who said what, and has an AI review each call (issue type,
   details, mood, outcome, how the RM handled it, summary). These real calls are the material for measuring and
   improving the agent. Two other Eko teams also receive recordings from it (Prachi's SBI CRM and Mansi's AutoGMap).

The project is built by **Akanksha Kashyap** (Eko intern) with Claude Code as the main coding assistant; a teammate
has access to the GitHub repo.

**The overall path:** make the agent good on real CSP speech (measured) → teach it from real calls → one-RM pilot in
the browser → real phone calls through Knowlarity → harden for production and scale to more RMs.

---

## 2. Ground rules (non-negotiable)

These come from the project owner and are enforced in code where possible:

1. **Never call a real CSP for testing**: no phone calls, SMS or automated outbound, until the agent is signed off.
   `agent.start_call` refuses real CSPs unless `REAL_CSP_CALLS=1` (default off). All testing uses synthetic test CSPs
   (codes starting `TST`, phones starting with 5). Even after launch: no campaign calls without a real reason.
2. **The RMs' calling sheet is read-only reference data.** Originals are kept byte-for-byte (checksums); the app works
   from an imported copy.
3. **Privacy.** No real data in git (a pre-commit hook and `.gitignore` block spreadsheets, databases and `.env`).
   Personal numbers (Aadhaar, PAN, card, account, phone, OTP) are masked in every transcript before storage or any
   LLM. The agent's LLM sees only a CSP's code and first name; slab and money figures are computed and spoken by the
   app, never by the LLM.
4. **Sign-in** only for proven company emails (`eko.co.in`, `ekosupport.in`) via Google or email confirmation.
   No admin approval step.
5. **Measure before and after.** Every agent change is checked against the scorecard; keep it only if it doesn't get
   worse.

**How the owner likes to work (important for whoever guides this):**
- Act on the real system, not assumptions. Live data exists only on the server; the laptop database is stale
  test data. Check the live logs before drawing conclusions.
- Get the real error/traceback and prove which code is live before changing or redeploying anything.
- Don't ask obvious questions that the code or data can answer.
- All Claude-quality LLM work in scripts goes through the owner's own **Claude Code CLI** (`claude -p`), not a paid
  API key. Keep the CLI on new pieces until it has been measured; propose a stack change only with numbers.
- Document every major change as a `.md` in `docs/`, commit and push.
- Keep the daily task tracker (`Task_Tracker_Eko_Sahayak.xlsx`) up to date.

---

## 3. How it is built

### 3.1 Stack

| Part | Technology |
|---|---|
| Backend | Python 3.12, FastAPI + uvicorn, one process (`app/main.py`, ~2,950 lines) |
| Database | SQLite (WAL) at `/app/data/eko_agent.db` on a persistent volume (Postgres planned) |
| Frontend | Plain HTML/JS pages in `static/` (no build step); harness page uses vendored Zustand |
| Speech-to-text (recordings) | **Sarvam** `saaras:v4`, Hindi-English codemix, 2 speakers, diarised (`app/sarvam.py`) |
| Speech-to-text (live agent) | Groq Whisper (`app/stt.py`) |
| Agent brain | Claude via Claude Code CLI on the laptop (`LLM_PROVIDER=claude-code`); **Groq free tier on the server** (no CLI there); rules engine as last resort |
| Recording review + summaries | Groq free tier on the server (`app/recordings.py`, `app/report.py`) |
| Voice (text-to-speech) | Microsoft Edge TTS, Hindi voice (`app/tts.py`) |
| RM voiceprints | sherpa-onnx speaker embedding (3D-Speaker ERes2Net) (`app/voiceprint.py`) |
| Phone app | Android, Kotlin (`uploader/`) |
| Telephony (built, not live) | Knowlarity voice streaming over WebSocket (`app/telephony.py`) |
| Hosting | Eko's self-service platform `eko-deploy` on the shared indev.eko.in server, Docker, blue/green |

### 3.2 Main modules

| File | What it does |
|---|---|
| `app/agent.py`, `app/llm_engine.py`, `app/rules_engine.py` | Call flow, LLM decision per turn (provider chain), rule-based fallback |
| `app/taxonomy.py`, `app/spoken.py`, `app/i18n.py` | 11 issue types with required details/priority/SLA; spoken Hindi numbers → digits; language handling |
| `app/recordings.py` | Upload tokens, receiving uploads, masking, Sarvam transcription, LLM review, queue, Sarvam redo of old calls, corrections, exports, Prachi hand-off |
| `app/report.py`, `app/call_metrics.py`, `app/misheard.py` | Long-call summaries, per-call metrics, learned misheard-word hints |
| `app/autogmap.py`, `app/prachi_sync.py`, `app/integrations.py` | AutoGMap push + applicant sync; Prachi DC sheet sync; API keys and webhooks for other systems |
| `app/auth.py`, `app/google_auth.py` | Accounts, sessions, lockout, Google sign-in |
| `app/telemetry.py`, `app/approval_gates.py`, `app/context_wipe.py`, `app/drift_repair.py` | Decision traces, corrections log, Eko Context & Harness standard |
| `app/kb_import.py`, `app/synthetic.py`, `app/simulator.py` | Real data import, synthetic test CSPs, simulated calls |
| `app/telephony.py` | Knowlarity WebSocket call layer |
| `evals/` | Scorecard (`python -m evals.run`), synthetic phone audio, STT benchmark |
| `finetune/` | Phase 12 tools: extract use cases from calls, build tree/playbook/real test cases |

### 3.3 Users and pages

- **Roles:** Admin (everything), Ops (all calls and recordings), RM (only their own CSPs, calls, recordings).
- **Pages:** call console, RM dashboard, Ops dashboard + Performance Trends, recordings page (listen, read, correct,
  mark checked, Word download, call metrics, learning stats), `/harness` (Admin/Ops), `/admin` (DCs, Employees,
  allowed numbers, upload tokens, RM voice samples, backup/restore).

### 3.4 The three uploader modes

| Mode | Who | What is uploaded | Transcribed | Goes to |
|---|---|---|---|---|
| RM | Relationship managers | Every call on the Eko SIM | Yes (Sarvam) | Recordings page; Prachi's CRM |
| DC | District Coordinators | Only calls with numbers on the allowed list, after one-time consent | Yes | Prachi's CRM |
| Employee | Internal staff | Every call | No | Mansi's AutoGMap (only calls with applicants) |

The allowed-numbers list is currently shared by all DCs (rows with no DC); per-DC lists can be added later.

### 3.5 Recording lifecycle

Phone uploads ~3 min after the call (8 pm safety run) → stored once by SHA-256 under `rmX/`, `dcX/`, `employeeX/` →
status `new` → processing thread: Sarvam transcript (cached in `stt_json`, so retries don't pay twice) → sentence
split → masking → voiceprint picks the RM's voice → LLM review → summary → status `done`. Failures retry after 10
and 20 minutes, then `failed`. A separate "Sarvam redo" job re-transcribes old recordings not yet done by Sarvam,
10 at a time every 10 minutes, newest first, and only when no new uploads are waiting. Recordings a person has
corrected or checked are never redone.

---

## 4. What has been done (timeline)

| When | Phase | What |
|---|---|---|
| to 16 Oct | 1 | Working prototype: full call flow, 11 issue types, Hindi/English, tickets, escalation, console, dashboards, simulator, scorecard |
| 16 Oct → | 2 | Scorecard (24 cases), synthetic phone audio, spoken numbers (details 70% → 83%), Claude brain (issue type 100%, action 100%, details 94.4%) |
| 21–23 Oct | 4 | Recordings pilot: Android uploader + server processing + recordings page |
| 23 Oct | 3 | Real data: calling sheet imported (3 RMs: Vandana, Shiwani, Amuda; 535 CSPs; monthly targets). Slab rule decoded and matched 100% for Jul–Oct. Synthetic test CSPs |
| 23 Oct – 18 Nov | 5 | Roles, Google sign-in, email proof, lockout, privacy guards, secret clean-up |
| 26–30 Oct | 6 | Learning loop: decision traces, correction log, "Why" panel, misheard words, review queue, Performance Trends |
| 27–29 Oct | 7 | Eko Context & Harness standard, parts 1–4 (context tiers, harness page, approval gates, context chips); part 5 (drift) partly |
| 26 Oct – 19 Nov | 8 | Live on eko-deploy; persistent data volume; rollbacks; log rotation. Incident 12 Nov: 358 recordings lost after a release, 367 recovered |
| 6–19 Nov | 9 | Three uploader modes, DC consent, admin panel, bulk Excel load, backup/restore, Eko-branded app |
| 11–19 Nov | 10 | AutoGMap live (applicant sync every 15 min, push of employee calls; confirmed by Mansi, rec #819) |
| 20–23 Nov | 11 | STT A/B test on 20 real calls: **Sarvam won** (74% more words, both voices found in 20/20 vs 9/20, 4x faster). Switched to Sarvam-only; call metrics panel; batch redo of old recordings |
| 24 Nov | 10 | Prachi hand-off rebuilt to the format agreed with Prachi (RM and DC calls, signed 1-hour audio links, per-record results). Shared allowed-numbers fix (DC uploads were all being rejected; Excel `.0` numbers) |
| 25 Nov | 11 | RM voiceprints: the RM's voice decides which speaker is the RM (20/20 on the test calls vs AI 19/20) |
| 27 Nov | 12 | Fine-tuning groundwork: 86 use-case instances from 66 calls, 73-node use-case tree, ID formats, terminology, instruction examples |
| 30 Nov | 12, 14 | Playbook from 43 real CSP calls added to the agent prompt; real-call scorecard (25 DRAFT cases). Knowlarity call layer + simulator built |
| 11 Dec | 11 | Sarvam has credits again. Fixed the live redo job (it crashed every run with "database or disk is full"); queue now newest first |

---

## 5. Where we stand today (11 Dec 2026)

### 5.1 Working

- Live site healthy on r0176; Google sign-in, admin panel, recordings page, harness.
- Uploader app uploading automatically (RM, DC, Employee modes).
- **Sarvam transcription is running again.** On restart, 914 recordings that had audio but no transcript were put
  back in the queue; they are being processed newest call first. Recording IDs now run past 1,990.
- AutoGMap push live.
- Voice agent works end to end in the browser with test CSPs.

### 5.2 Today's fixes (commits 8973056, 2291ce7)

1. The Sarvam redo job sorted whole rows (including large transcripts) and overflowed the container's small temp
   space, so it crashed on every run and redid nothing. It now sorts only small columns.
2. A Sarvam account error (401/402/403, e.g. out of credits) now stops the batch without counting a failed try, and
   tries lost that way during the credit outage are given back.
3. The waiting queue was oldest-first; it is now newest-first.

### 5.3 Biggest open problems, in order

1. **Groq free-tier limit is now the bottleneck.** Sarvam transcribes fine, but the AI review step after it runs on
   Groq's free plan. As of 08:07 UTC today the run stopped on "Groq rate limit" with **744 recordings still waiting**.
   At about 100–140 reviewed calls a day, the backlog takes roughly a week, and each recording only appears as
   transcribed once its review succeeds (the Sarvam text is saved, but not shown until then). Options: (a) a paid LLM
   plan (Claude API or paid Groq), which needs a management decision; (b) change the pipeline to show the Sarvam
   transcript right away and do the review later when quota allows; (c) wait it out. Groq also sometimes returns a
   malformed tool call (HTTP 400), which is retried.
2. **Cut-short recordings.** In the Nov analysis, 2 of 3 RM recordings (294 of 442) held under 80% of the call,
   usually 1–2 seconds of a multi-minute call. This is a phone/dialer recording problem; no STT engine can fix it.
   Needs investigation on the RM's phone (model, dialer app, Android recording settings).
3. **Agent reply speed.** On the laptop the Claude CLI takes 10–20 s per turn and often hits the 20 s timeout, so the
   rules engine answers instead. A simulated Knowlarity call measured ~24.5 s from the caller stopping to the agent
   speaking (CLI 15–19 s, Edge TTS ~4.4 s, STT 1.3 s). Unusable on a real phone line. This also hides any effect of
   prompt changes (the playbook showed no measurable gain because of it).
4. **Only one RM uploading** (Vandana's phone); the other two RMs' phones are not set up.
5. **Prachi feed is off.** The code is ready and in the agreed format, but the feed stays off until the
   `PRACHI_SEND_FROM` secret is set after a successful test send; Prachi will then rotate the shared secret.
6. **Test suite:** 50 tests fail on `main` (48 in `tests/test_agent.py`, 2 in AutoGMap tests). They failed before
   recent changes too; they need triage. Full run takes ~13 minutes.

### 5.4 Things to verify

- RM voice samples uploaded on `/admin` for all 3 RMs (Shiwani's sample is only 30 s; a longer one may be needed).
- Voiceprint agreement on new RM calls (`timing_json.voiceprint.ai_agreed`).
- The Sarvam credit balance against the backlog (~₹45 per audio hour; ~19 h of older audio ≈ ₹855).

---

## 6. What's next

### 6.1 Immediately
1. Decide how to get past the Groq limit (see 5.3.1) so the backlog of ~744 is reviewed in days, not a week.
2. Watch the Sarvam redo until the backlog clears; then the redo job continues with older non-Sarvam transcripts.
3. After clearing: rebuild the Phase 12 learning set, playbook and real-call cases from the much larger set of
   Sarvam transcripts.

### 6.2 Phase 11 — Transcription quality (in progress)
- Finish the backlog; weekly accuracy report (word error rate and wrong-speaker share on checked calls).
- Investigate and fix cut-short recordings on the phones.
- Alert when recordings pile up.

### 6.3 Phase 12 — Teaching the agent from real calls (groundwork done)
- A person checks the DRAFT labels in `data/finetune/real_cases.csv`.
- **Fix agent latency/timeouts first**, then measure the playbook again.
- Add categories for what real calls are mostly about (wallet withdrawal / settlement / limits currently fall into
  `general_query`).
- Score follow-up turns, not only the first reply.
- Get Eko's real ID formats (transaction ID, UTR, CSP code); add Eko vocabulary to transcription.
- Model fine-tuning only if instructions + examples stop improving the scorecard.

### 6.4 Phase 13 — One-RM pilot
Choose the RM and success targets; RM uses the agent in the browser on real issues and reviews every call/ticket;
set up the other RMs' phones; clear test calls from dashboards first.

### 6.5 Phase 14 — Real phone calls (Knowlarity)
Code exists for inbound (`app/telephony.py`, `docs/KNOWLARITY_TELEPHONY.md`). Needed: Knowlarity to enable voice
streaming and confirm the protocol (production host, audio format, hang-up/barge-in events, outbound API); bring
turn latency under ~2 s; allowlist of test numbers, off by default; then a pilot with one RM's CSPs.
Note: the platform route currently has `websocket = false` in `eko-deploy.toml`, which must change for telephony.

### 6.6 Phase 7 part 5 — Drift detection
Automatic prompt-version detection works; still to do: behaviour-based drift (hourly), replay against the scorecard,
approval flow and version timeline UI.

### 6.7 Phase 15 — Production hardening
Automatic daily backups with a tested restore; pinned package versions (none are pinned today); Postgres;
data-in-India and privacy review; cold storage for old audio; network isolation on the shared server; agreed
recording-consent approach; monitoring/alerts for uploads, hand-offs, queue size and API limits.

---

## 7. Decisions waiting on management

1. **Paid LLM plan** (Claude API or paid Groq): removes the daily limit now blocking the backlog, and brings agent
   replies toward 1–2 s, which real phone calls need. (The owner's stance: keep the Claude CLI until measured; the
   measurements above are that evidence.)
2. **Sarvam budget:** about ₹1,000 per RM per month (~₹45 per audio hour), plus up to ₹855 once for old recordings.
3. **Knowlarity** account and test number.
4. **Recording consent** approach (only Google's dialer announces recording).
5. **Pilot RM and success targets.**

## 8. Waiting on others

| From | What |
|---|---|
| Prachi's team | Test send sign-off, then rotated secret; date to switch the feed on |
| Mansi's team | Full test with their 5 test phones |
| Eko product/tech | Real ID formats; SOP documents; access to the ticketing tool |
| Calling sheet owner | Restrict the Google Sheet (it was downloadable by anyone with the link) |
| Knowlarity | Streaming enabled; protocol confirmation |
| Server admin | Network isolation; http→https redirect fix |
| RMs | Phones set up for the other two RMs; longer voice sample from Shiwani |

---

## 9. Operating notes

- **Deploy:** commit and push to GitHub → SSH to the server (password login only, no keys) →
  `cd ~/voice_agent && git pull --ff-only` → `eko-deploy validate rm-voice-agent` → `eko-deploy deploy
  rm-voice-agent` (≈3–4 min; run in background). The platform builds from the server folder, not from GitHub.
  `eko.yml` is ignored; config is `eko-deploy.toml`. Health check `/healthz`. Rollback: `eko-deploy rollback`.
- **Logs:** `eko-deploy logs rm-voice-agent --tail N`. No shell inside the container; no sudo.
- **Secrets:** declared in `eko-deploy.toml` and set with `eko-deploy secret set rm-voice-agent NAME --stdin`.
  Names starting `EKO_`/`DOCKER_` are reserved. A declared but unset secret fails the deploy.
- **Shared server:** never use broad `pkill`/`killall`.
- **Live data** is only reachable through the server (logs) or the web API with a signed-in session; the laptop
  `data/` database is old test data.
- **Container:** 512 MB RAM, read-only root filesystem except `/tmp` (small) and the `data` volume.

## 10. Costs (current understanding)

- Sarvam: ~₹45 per hour of audio incl. speaker separation (~₹1.15 per 1.5-min call). One RM ≈ 23 h/month ≈ ₹1,030.
- LLM per recorded call: ~4,300 tokens (review ~2,400 + summary ~2,000); free on Groq within daily limits.
- Employee calls are not transcribed (no cost). Knowlarity: to be quoted.

## 11. Glossary

| Term | Meaning |
|---|---|
| RM | Relationship Manager (Eko staff who look after a group of CSPs) |
| CSP | Customer Service Point: a shopkeeper offering Eko services |
| DC | District Coordinator |
| DMT / AePS / BBPS | Money transfer / Aadhaar cash withdrawal / bill payments |
| PMJDY, PMJJBY, PMSBY, APY | Government schemes CSPs enrol people into (spoken as JBY, SBY, APY) |
| Slab | A CSP's monthly level: the highest slab where at least 3 of the 4 schemes meet that slab's target |
| UTR | Reference number of a bank transfer |
| Scorecard | Fixed test set measuring issue type, details, next action, speed |
| Backfill / redo | Re-transcribing old recordings with Sarvam |
| Prachi / Mansi | Owners of the SBI relationship CRM and AutoGMap, the two downstream teams |
