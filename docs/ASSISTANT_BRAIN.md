# The Sahayak assistant's brain: free models in a chain (21 Dec 2026)

The assistant (help chat + feedback buttons) never shares a quota with the live voice agent and never needs a paid
key. Code: `app/assistant/core.py` (`chain()`, `_chain_step`, `_openai_step`), the slow-answer polling in
`app/main.py` (`/api/assistant/ask`, `/api/assistant/pending/{id}`) and `static/assistant.js`.

## The chain (tried in order for every model step)

| # | Brain | Why | Free limit |
|---|---|---|---|
| 1 | Groq `qwen/qwen3.8-27b` | tool calls work; not the voice agent's main model (`gpt-oss-120b`); only its fallback | 100 requests/day, 8,000 tokens/min |
| 2 | Groq `openai/gpt-oss-20b` | also used by recording reviews as their second choice | 100 requests/day, 8,000 tokens/min |
| 3 | Gemini `gemini-3.5-flash`, then `gemini-3.5-flash-lite` | free tier; Gemini's thought signatures are carried between steps | Google free tier |
| 4 | Ollama `gpt-oss:20b` on the server (CPU) | always there; slow | none |

- Groq's free limits are per model and per organization (read from the response headers on 21 Dec). The one Groq
  model nothing else uses, `openai/gpt-oss-safeguard-20b`, allows only 2,000 tokens/min: less than one assistant
  request (about 2,350 tokens with the tool list), so it can't be the assistant's model.
- `gemini-2.5-flash` is no longer available to new users (404), so the chain uses 3.5 Flash / Flash-Lite.
- A brain that is rate-limited, down, or writes a broken tool call is skipped (for the limit's reset time) and the
  next one answers that step; the rest of the question stays on the brain that answered. Short per-minute waits
  are not waited out (`ASSISTANT_RATE_WAIT`=0 since 21 Dec, the owner's rule: any free limit -> the next model at once).
- Each answer records which brain gave it (`assistant_messages.model`, and `brain` in the reply).
- `ASSISTANT_GROQ_API_KEY`, when set, is used for Groq instead of `GROQ_API_KEY`. It is not in `eko-deploy.toml`'s
  secrets list (a listed but unset secret fails the deploy): add it there and redeploy once it is set.
- Overrides: `ASSISTANT_CHAIN` (comma list of `prov:model`), `ASSISTANT_BRAIN` pins one brain (tests),
  `ASSISTANT_OLLAMA_URL` (default: this container's gateway on port 11435), `ASSISTANT_RATE_WAIT`.
- Status for staff: `GET /api/assistant/brain` (chain, skipped brains and until when, answers today by brain, whether
  Ollama is reachable).

## Slow answers

The panel asks, the server answers within about 20 s when it can; otherwise it returns `{"pending": id}` at once
when the Ollama step starts (or after 20 s) and the panel shows "This may take a minute: the backup brain on our own
server is answering." (or "Still thinking…") and polls every 3 s. So no proxy timeout cuts a slow answer. Loading
`gpt-oss:20b` cold took 343 s on 21 Dec; warm, a short tool call took 10.6 s.

## Ollama access from the container (server change, 21 Dec)

The Ollama server is the owner's `ollama-ci.service` (Smriti's), bound to `127.0.0.1:11434` only. It was **not**
changed (Smriti's clients use loopback). Added instead, as a user systemd service of the same account:

```
~/.config/systemd/user/sahayak-ollama-forward.service
ExecStart=/usr/bin/socat TCP4-LISTEN:11435,bind=10.219.0.65,range=10.219.0.64/27,reuseaddr,fork TCP:127.0.0.1:11434
```

- `bind=10.219.0.65`: listens only on the gateway address of the rm-voice-agent container network
  (`br-befbe8dc54b8`, 10.219.0.64/27), never 0.0.0.0, nothing on the LAN/public addresses.
- `range=10.219.0.64/27`: connections from any other source are refused (checked: a connection from the host's LAN
  address 192.168.1.5 was refused "due to range option"; nothing listens on 192.168.1.5:11435; from the laptop,
  indev.eko.in:11435 and 10.219.0.65:11435 are unreachable).
- Undo: `systemctl --user disable --now sahayak-ollama-forward.service` and delete the file.
- If eko-deploy ever moves the project to another network, the forwarder fails to bind (it restarts every 10 s and
  logs it) and the chain simply ends at Gemini; set the new gateway in the unit file.

## The Ollama relay (21 Dec, second fix)

No assistant request ever reached Ollama through the forwarder above (Ollama's log shows none from the app), and
Smriti, on the same host, reaches this Ollama through a pull relay too: containers here likely can't open
connections to the host. So the app tries the direct route (checked at most once a minute) and otherwise hands the
step to a **relay**:

- `scripts/assistant_relay.py`, a user systemd service on the host (`sahayak-assistant-relay.service`), long-polls
  `GET /api/assistant/relay/next` over HTTPS, runs the job on `127.0.0.1:11434`, and posts the answer to
  `POST /api/assistant/relay/{id}`. Both routes need `ASSISTANT_RELAY_TOKEN` (an eko-deploy secret; on the host in
  `~/.config/sahayak-relay.env`, mode 0600). No port is opened anywhere.
- Jobs live in the app's memory and are handed out once; an answer for an unknown job is refused.
- Every skipped brain is logged (`assistant brain ... skipped: why`), and 20 s after start-up the app logs which
  brains have keys and whether Ollama is reachable directly or through the relay.
- When every brain failed, the server's model gets one more try before the "busy" message.
