# Phone calls through Knowlarity (v1, inbound)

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

## Still to confirm with Knowlarity

The protocol above comes from a third-party guide (Verloop, Aug 2025), not Knowlarity's own docs.

- Production host for `update_wss_url` (the guide shows only a staging host) and how streaming is switched on.
- Whether outgoing audio is 16 kHz WAV, and whether `playAudio` messages queue or cut each other off.
- How we are told the caller hung up, whether the caller can interrupt, and how long Knowlarity waits for audio.
- The API for placing outbound calls with the stream attached.
