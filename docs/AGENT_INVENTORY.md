# Agent inventory: every LLM use in Eko Sahayak (18 Dec 2026)

Phase 0 of [AGENTIC_ARCHITECTURE.md](AGENTIC_ARCHITECTURE.md). Read from the code at commit time; "harness
coverage" says what tests and checks exist today for each use, not what is planned.

**Kinds:** *agent* = runs a multi-turn loop and takes actions; *single call* = one LLM request with a fixed output
shape; *offline script* = run by hand (or a batch runner) on the laptop, never in the product.

**Where:** *server* = the live app (indev.eko.in, `SAHAYAK_SERVER=1`); *laptop* = the developer's machine. The Claude
CLI (the developer's personal Claude login) runs only on the laptop, as a temporary development bridge: Anthropic's
terms do not allow a product to run on it, and the server refuses the CLI brain.

## 1. In the product (app/)

| # | Use | Kind | Where | Model(s) | Tools / output | Permissions (what it can change) | Guardrails | Harness coverage |
|---|---|---|---|---|---|---|---|---|
| 1 | **Voice agent brain** (`app/llm_engine.py`, driven by `app/agent.py` + `app/control.py`) | agent (one LLM call per CSP turn; code runs the call) | server: Groq chain (gpt-oss-120b → qwen3.8-27b by default, `AGENT_GROQ_MODEL`), Gemini Gemma 4, Ollama on the server CPU, Claude API only with an app key (none today), Rules fallback. laptop: also Claude CLI (Haiku/Sonnet) | forced `agent_turn` tool: reply, use case, slots, action, sentiment, summary, open items | creates tickets, escalates to the RM, closes the call, writes call/ticket rows. No approval step on any action | card-driven control in code (next question, end step), one question per turn, reply repair (promised times, figures nobody gave, password/OTP asks dropped), escalation on anger/fraud/person asked, max turns, rules fallback on any brain error | card tests (`evals/cards_test`: 108 frozen cases, 48 use cases, targets in docs/CARDS_TEST.md, blind Opus judge), inbound recognition (106 cases), old scorecard (`evals/run.py`, 18 cases), real-call A/B (`evals/real_ab.py`). Traces per turn (`telemetry.record_trace`, `/harness`). **No automatic regression check: all tests are run by hand on the laptop** |
| 2 | **Recording review + summary** (`app/recordings.py` `review_and_summary`, `app/llm_chain.py`) | single call (one per recording, retried later on rate limits) | server | Gemma 4 (Gemini API) → gpt-oss-20b on Groq (`RECORDINGS_LLM_CHAIN`); a self-hosted model by one setting (`LLM_SELFHOST_URL`) | `review_call` tool: speakers, issue, details, mood, outcome, RM handling, summary, detailed summary | writes the recording's review columns (the person's corrections are kept separately) | numbers masked before the LLM sees text; retried, never saved empty; "keep only what was said" prompt | review-vs-extraction check (`finetune/compare_review.py`, 30 calls, Opus judge, run once); review-model comparison (docs/REVIEW_MODEL_COMPARE.md). **No grounding check and no automatic regression check** |
| 3 | **Detailed summary, older path** (`app/report.py` `summarize`) | single calls (part notes, then one summary) | server, when the chain is off | `LLM_PROVIDER` model (Groq chain, or Claude API if a key is set) | markdown summary with [mm:ss] times | writes `report_md` | "copy numbers exactly, mark unclear" prompt; retries | none |
| 4 | **Call notes** (`app/call_notes.py`) | single call when a console/phone call ends | server (Groq) or laptop (Claude CLI); Rules notes without an LLM | the call's own brain | JSON notes: summary, decisions, open items, next steps | writes the call's notes; can email the RM a link (never CSP data) | falls back to notes built from what the agent recorded | none |
| 5 | **"Ask about this call"** (`app/main.py`, harness trace analysis) | single call | server | Claude API, `claude-opus-5-5`, `ANTHROPIC_API_KEY` | free text | read-only (answers a question about a trace) | staff only | none. **Does not work today: no valid app key on the server** |

Not LLM, listed because they look like it: `app/sarvam.py` (Sarvam speech-to-text API), `app/stt.py` (Groq
Whisper for the browser console), `app/voiceprint.py` and `app/diarize.py` (local speaker models),
`app/evaluator.py` (code scores of traces).

## 2. Offline scripts (laptop, Claude CLI = development bridge)

| Script | What it does | Model | Writes |
|---|---|---|---|
| `finetune/extract_calls.py` (+ `run_batches.py`) | use cases per call from the transcript | Opus | `data/finetune/extracted/` |
| `finetune/ground.py` | grounding: claims with line citations, separate verifier pass | Opus ×2 | `data/finetune/grounded/` |
| `finetune/build_tree.py`, `place_into_tree.py`, `suggest_merges.py` | use-case tree, placement, merge suggestions for ops | Opus | `tree.json`, `proposed_merges.json` |
| `finetune/build_dataset.py` | turn pairs, details, next action per call | Opus | `data/finetune/dataset/` |
| `finetune/cards_gen.py` (`build_cards generate`) | DRAFT use-case cards | Opus | `app/cards/generated.json` (goes live on the next deploy) |
| `finetune/build_playbook.py` | the older agent playbook | Opus | `app/playbook_*.md` |
| `finetune/compare_review.py`, `evals/extraction_check.py` | judges: live review vs extraction; extraction vs transcript | Opus | local results + docs |
| `evals/cards_test/build.py`, `run.py`, `report.py`, `reasons.py`, `inbound_ident.py` | card tests: cases, simulated CSP, the agent, judge, cause breakdown | Opus (cases, judge), Haiku (CSP actor, agent brain) | `data/cards_tests/`, docs/CARDS_ROUNDS.md |
| `evals/real_ab.py`, `evals/run.py`, `evals/llm_switch_compare.py`, `evals/brain_speed.py`, `evals/latency_stages.py`, `evals/ab_report.py`, `evals/stt_bench.py` | older A/Bs, scorecard, speed and STT benchmarks | Groq, Gemini, Opus judge | `evals/results/`, docs |

None of these runs on a schedule, and none blocks a deploy.

## 3. Findings asked for (confirmed in the code)

- **`approval_gates.needs_approval` is never called.** `app/approval_gates.py` defines a tool registry (ticket and
  escalation marked "requires approval") and `needs_approval()`, but no code path calls it. The `/api/approvals`
  routes in `app/main.py` only create, list, approve or deny requests by hand from the harness page. The voice agent
  creates tickets, escalates and ends calls with no gate.
- **Drift detection is only prompt-version tracking, and nothing triggers it.** `app/drift_repair.py` stores prompt
  code versions (hashes) and `detect_drift()` records a drift row when a version changes. Its "live scores" are
  whatever a caller passes in: no code computes behaviour from calls or tests. `track_prompt_version()` is never
  called; versions are registered only through `POST /api/prompt-versions` by hand. The `behavior_diverged` and
  `quality_drop` drift types exist in the schema but nothing writes them.
- **`app/claude_stt.py` was dead code: removed.** Nothing imported it, and the Claude CLI cannot transcribe audio, so
  it always fell back to Groq (docs/STT_AB_TEST.md already recommended removing it).

## 4. Coverage gaps (what Phase 1 starts on)

1. No test runs automatically; no release gate before `eko-deploy`.
2. No agent registry: model, prompt version, permissions and tests are spread over code and env.
3. Traces exist only for the voice agent's turns; reviews, notes and offline jobs leave none.
4. No alerts when a measure drops.
5. No approval on actions that can wait (card changes, outbound lists, closing tickets, settlement-account changes,
   deleting data).
