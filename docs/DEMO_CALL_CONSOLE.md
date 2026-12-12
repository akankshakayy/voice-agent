# The demo call console: brain picker, real-time voice, open items, call notes, full recording

Built 12 Dec 2026 for the manager demo of one live AI agent call (test CSPs only; `REAL_CSP_CALLS` stays off).
Run book: [DEMO_RUNBOOK.md](DEMO_RUNBOOK.md). Brain comparison: [BRAIN_AB_TEST.md](BRAIN_AB_TEST.md).

## What the console does now

| Need | How |
|---|---|
| Pick the brain | **Brain** dropdown before Start call: Groq (gpt-oss-120b, low reasoning, then qwen3.8-27b), Claude CLI (only where the CLI is installed and logged in: the laptop), Rules. Stored on the call (`calls.engine`); shown on the call status bar and the call page. A turn that fell back to rules says so (badge with the error). |
| Record the full conversation | Mic and the agent's voice are mixed in the browser (Web Audio API → one MediaRecorder), uploaded at hang-up (`POST api/calls/{id}/recording`), stored with the call (`calls.recording_path`, files in `call_recordings/` next to the database). Player in the console's notes and on the call page. The greeting says the call is recorded. |
| Reply in real time | Per-turn timing on every agent bubble: silence wait, speech-to-text, brain (+ server), voice = caller stopping → agent speaking. Running median/worst on the status bar. |
| Note open items | `open_items` in the agent_turn tool (cumulative: what, owner CSP/RM/Eko, by when). Live **Open items** panel. A raised ticket is always an RM open item with its SLA. |
| Call notes at hang-up | One LLM call on the call's own brain (`app/call_notes.py`): summary, discussed, decided, open items, next steps (owner, timing if said). With Rules or if the LLM fails, notes are built from the call record. **Copy for WhatsApp**, **Download Word** (.docx on the laptop, Word-readable .doc on the server), **Email the RM** (a link to the call page only: emails never carry CSP data). |

## Speed: what was done

- **Claude CLI session** (`CLAUDE_CLI_MODE=session`, default): one long-running `claude -p --input-format
  stream-json` per call, started while the greeting plays. Our prompt replaces Claude Code's; no tools, MCP,
  settings, slash commands or saved sessions; thinking off (`alwaysThinkingEnabled=false` + `--effort low`; the env
  var `MAX_THINKING_TOKENS=0` alone did not stop it). The whole transcript goes with every turn, so the call log, not
  the session's memory, is the truth.
- **Voice**: replies start with a ready-made acknowledgement ("समझ गई जी।", "ठीक है जी।"), synthesised at start-up,
  so the caller hears the agent at once while the next sentence is made. The server starts synthesising each reply's
  first sentence before its HTTP answer leaves; the console plays sentence by sentence.
- **Silence wait**: 0.8 s by default (was 1.2 s), adjustable in the console; a caller must have spoken 0.4 s before a
  pause counts, so a short "haan…" doesn't cut them off.
- Fixed phrases are synthesised at start-up (`TTS_WARM`, off on the server because its internet is slow).

## Outbound calls in the console

Direction = Outbound offers: Support, Ticket follow-up, Activation check-in, **Slab target reminder**, **Pending
document reminder**. For the slab reminder the app computes the CSP's slab and the fewest extra enrolments (3-of-4
rule, `app/outbound.py`) and speaks them itself; the agent asks for a commitment, handles push-back as the outbound
playbook says, and records the commitment as a CSP open item with its date. A pending-document reminder names the
document from the CSP's open onboarding ticket.

## Playbook

`finetune/build_playbook.py` builds it from the full use-case tree (8 use cases, 66 calls, 86 instances) through
the Claude CLI, split by who started the call: `app/playbook_inbound.md` (46 instances → 19 call types, 6,280
chars) and `app/playbook_outbound.md` (40 instances → 10 call types, 6,691 chars). A call reads only its
direction's part. `AGENT_PLAYBOOK=legacy` uses the old 43-call playbook, `off` none.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_GROQ_MODEL` | `openai/gpt-oss-120b,qwen/qwen3.8-27b` | The agent's Groq chain |
| `CLAUDE_CLI_MODEL` | `haiku` | The Claude CLI brain's model |
| `CLAUDE_CLI_MODE` | `session` | `session`, `lean` (one CLI per turn) or `legacy` |
| `REVIEW_GROQ_MODEL`, `SUMMARY_MODELS` | `openai/gpt-oss-20b` | Recordings review: never the agent's models |
| `RECORDINGS_PAUSE` | empty | `1` pauses the review backlog; `10:00-19:00` pauses it in that window daily |
| `TTS_PREFETCH`, `TTS_WARM` | `1` | Voice prefetch / start-up warm-up |
| `CALL_NOTES_LLM`, `NOTES_CLI_MODEL` | `1`, the CLI model | LLM-written notes on/off; model for CLI notes |

## Measuring

```bash
.venv/bin/python -m evals.brain_speed --variants session:haiku,groq --runs 5 --out data/ab/ab.json   # A-D, per brain
.venv/bin/python -m evals.latency_stages --brains claude-code,groq        # per-stage time through the running app
.venv/bin/python -m evals.run --brain claude-code --no-stt --no-tts       # scorecard (evals/cases.csv, A-D cases)
```

## Why Groq and the recordings review are separated

Groq's free daily token limits are per model and shared by every key in the organization; the laptop's key and the
server's are in the same organization. On 12 Dec the recordings backlog had used 199k of 200k tokens on all three
models, so the agent had nothing left. Reviews now use only gpt-oss-20b. When the new Gemini key arrives, the review
moves to the Gemini chain (`app/llm_chain.py`) for good.
