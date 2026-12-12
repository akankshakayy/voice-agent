# Phone calls through Knowlarity (inbound, and outbound behind a switch)

CSPs call a Knowlarity number; Knowlarity streams the call audio to Sahayak over a websocket and plays back what
Sahayak says. The agent is the same one the browser call console uses (`agent.start_call / handle_turn / hangup`),
with the Claude CLI as its brain. The first goal is to **measure** it on real phone calls before changing the stack.

## How a call flows

```
CSP's phone -> Knowlarity number (voice streaming on)
  -> wss://<our host>/telephony/knowlarity/<KNOWLARITY_WS_KEY>
     start frame (uuid, from, metadata.call_type) -> caller allowed? -> agent.start_call -> greeting
     caller audio (16-bit PCM, 16 kHz) -> end of speech (700 ms quiet) -> speech to text (Sarvam, else Groq)
       -> agent.handle_turn (Claude CLI) -> Edge voice -> WAV in a playAudio message
     agent ends the call -> playAudio with textContent "asr_disconnect=true"
```

- **Filler:** if the reply is not ready after 1.5 s, the caller hears "जी, एक सेकंड।" so the line is not silent and
  Knowlarity does not drop the stream.
- **Talking while the agent thinks:** what the caller says is kept and answered next. While the agent is speaking,
  the caller's audio is ignored (Knowlarity documents no way to interrupt our audio).
- **Caller hangs up:** `agent.hangup` runs, so a half-captured issue still reaches the RM.
- **Safety while testing:** only numbers in `TELEPHONY_ALLOWED_CALLERS` reach the agent; anyone else hears a short
  message and the call ends. Real CSPs stay blocked by the existing test-only rule.

Code: `app/telephony.py`; endpoint in `app/main.py`; tests in `tests/test_telephony.py`.

## Settings

| Variable | Meaning |
|---|---|
| `KNOWLARITY_WS_KEY` | Secret part of the websocket URL. Required; without it every connection is refused |
| `TELEPHONY_ALLOWED_CALLERS` | Comma-separated test numbers (last 10 digits are compared). Empty = nobody |
| `KNOWLARITY_API_TOKEN`, `KNOWLARITY_API_KEY` | For registering the URL with Knowlarity |
| `KNOWLARITY_API_BASE` | Knowlarity streaming API host (default: the staging host from the guide) |
| `SARVAM_LIVE_MODEL` | Sarvam model for live speech-to-text (default: the recordings model) |
| `TELEPHONY_VAD_RMS`, `TELEPHONY_END_SILENCE_MS`, `TELEPHONY_FILLER_AFTER_S` | Speech detection and filler tuning |

## Commands

```bash
# point the Knowlarity number at us (after Knowlarity switches on voice streaming)
.venv/bin/python -m app.telephony register --number +91XXXXXXXXXX --url wss://HOST/telephony/knowlarity/KEY
# rehearse a call without Knowlarity: each file is one thing the caller says
.venv/bin/python -m app.telephony simulate a.mp3 b.mp3 --url ws://localhost:8765/telephony/knowlarity/KEY
# latency per step for every phone turn so far (data/logs/telephony_turns.jsonl)
.venv/bin/python -m app.telephony report
```

The Claude CLI is not installed on the Eko server, so phone tests with the CLI brain run from a laptop that has it,
reachable by Knowlarity through a tunnel (for example `cloudflared tunnel --url http://localhost:8765`).

## First measurement (30 Nov 2026, simulated call, 4 turns, Groq speech-to-text)

| Step | Median | Worst |
|---|---|---|
| Speech to text (Groq; Sarvam had no credits) | 1.3 s | 1.6 s |
| Claude CLI reply | 15-19 s | 20 s (then the 20 s timeout hands the turn to the rules engine) |
| Voice generation (Edge) | 4.4 s | 6.0 s |
| **Caller stops speaking -> agent starts replying** | **24.5 s** | **25.4 s** |

The call itself went right (AePS issue, transaction ID, amount, date and bank captured, ticket raised), but a
24-second wait per turn is not usable on a real phone line. The Claude CLI accounts for most of it, and Edge voice
for most of the rest. These numbers are the baseline to beat.

## Outbound calls (agent calls the CSP)

Off by default. Nothing is dialled unless **all** of these hold:

1. `TELEPHONY_OUTBOUND=1`
2. the number is in `TELEPHONY_ALLOWED_CALLERS` (start with your own number only)
3. the CSP is a test CSP (`REAL_CSP_CALLS` stays off, so real CSPs are refused)
4. Knowlarity's outbound API is configured: `KNOWLARITY_OUTBOUND_URL`, `KNOWLARITY_OUTBOUND_BODY`, `KNOWLARITY_NUMBER`,
   `TELEPHONY_PUBLIC_WSS` (the public `wss://` host, e.g. the laptop tunnel)

How a call flows:

```
POST api/telephony/outbound {csp_id, dial, purpose, brain}     (admin only)
  -> place_outbound(): one-time token, Knowlarity API call with stream_url = wss://HOST/telephony/knowlarity/KEY?o=TOKEN
  -> Knowlarity rings `dial`; when answered it opens our stream with ?o=TOKEN (call_type outbound)
  -> agent.start_call("outbound", purpose, test CSP, brain): the agent speaks first
     greeting: "Eko सहायक, Eko की AI assistant, {RM} जी की तरफ़ से ... यह call record की जा रही है।" + why we called
     (slab target: the app speaks the exact slab figures; the LLM never states numbers)
  -> the same turn loop as inbound; the call ends with call notes and a recording
```

A stream with no matching token, a token for another number, or an expired token (5 min) is hung up at once.
`KNOWLARITY_OUTBOUND_BODY` is a JSON template (`$to`, `$from_number`, `$stream_url`, `$token`); the default is a guess
until Knowlarity answers (questions below).

## Recording and call notes

Every phone call is recorded server-side: the caller's audio as it arrives plus the agent's audio at the moment it
played, mixed into one file (`call_recordings/call-<id>.ogg`, next to the database), attached to the call
(`calls.recording_path`). At hang-up the same call notes as the console are written (summary, discussed, decided,
open items, next steps) and shown with the recording on the call page (Ops → call).

## Running from the laptop (Claude CLI brain on phone calls)

The Claude CLI is only on the laptop, so phone tests with it run there, reachable through a Cloudflare quick tunnel:

```bash
# .env: KNOWLARITY_WS_KEY=<long random>, TELEPHONY_ALLOWED_CALLERS=<your number only>
scripts/phone_tunnel.sh        # app on :8765 + tunnel; prints the wss:// URL to register with Knowlarity
.venv/bin/python -m app.telephony register --number +91XXXXXXXXXX --url wss://<tunnel>/telephony/knowlarity/<KEY>
```

The script runs the app with `TELEPHONY_ONLY=1`: anything that comes through Cloudflare can reach only
`/telephony/*` and `/healthz`, never the dashboards or the dev-mode admin bypass. It refuses to start if
`REAL_CSP_CALLS` is on or no allowed number is set. cloudflared must be installed first (no Cloudflare account is
needed for a quick tunnel). The quick-tunnel URL changes on every start: re-register it.

Rehearse without Knowlarity (no phone involved):

```bash
# inbound: each file is one thing the caller says
.venv/bin/python -m app.telephony simulate a.mp3 b.mp3 --url ws://localhost:8000/telephony/knowlarity/KEY
# outbound slab reminder as test CSP TST01012: the agent speaks first, then each file is one caller turn
.venv/bin/python -m app.telephony simulate yes.mp3 --outbound TST01012 --purpose slab_target --brain claude-code \
    --url ws://localhost:8000/telephony/knowlarity/KEY
```

## What we still need from Knowlarity

The protocol above comes from a third-party guide (Verloop, Aug 2025), not Knowlarity's own docs. **No real call is
placed until Knowlarity has answered these and only the test number is allowed.**

**Streaming protocol**
1. The exact start frame: field names (`uuid`, `from`, `to`, `sample_rate`, `metadata.call_type`) and whether custom
   query parameters on our URL (`?o=TOKEN`) are passed through unchanged, or another way to tie a stream to our call.
2. Are the caller's audio frames always sent as binary 16-bit little-endian PCM, mono? At what rate (8 or 16 kHz),
   and in what frame size?
3. Production host and auth for `update_wss_url` (the guide shows only a staging host), and how voice streaming is
   switched on for our number.

**Outbound API**
4. The endpoint, auth headers and body for placing an outbound call with our stream attached (click-to-call /
   campaign API): which fields take the customer number, our Knowlarity number (caller ID) and the `wss://` URL.
5. The response: the call id it returns, and whether we get callbacks for ringing / answered / busy / no answer.
6. Can a test account place outbound calls to one whitelisted number only (our own) while we test?

**Audio we send**
7. The format `playAudio` accepts: WAV at 8 or 16 kHz? mp3? Is there a size or length limit per message?
8. Do `playAudio` messages queue one after another, or does a new one cut off the one playing? Can we stop our audio
   mid-play (needed for barge-in)?
9. How long does Knowlarity wait for our audio before it treats the stream as dead?

**Hang-up and barge-in events**
10. How are we told the caller hung up: a text event (its exact name; we already end the call on events named
    stop / hangup / disconnected / call_ended / completed), or only the websocket closing?
11. Does `textContent: "asr_disconnect=true"` hang up the call for both directions?
12. Barge-in: is the caller's audio still streamed to us while our audio plays, and is there an event when the
    caller starts talking over us? (Today the agent ignores the caller while it speaks.)
13. DTMF: are key presses sent as events?

**Recording and compliance**
14. Does Knowlarity also record the call on its side, and can we get that file? (We record both sides ourselves.)
15. Any requirement on the "this call is recorded" announcement wording or timing (ours is in the greeting).
