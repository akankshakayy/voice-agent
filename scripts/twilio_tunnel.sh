#!/usr/bin/env bash
# The agent for a Twilio call: a second copy of the app on :8766 that the internet can reach only at /telephony/*.
# Prints the TELEPHONY_PUBLIC_WSS line for .env. Calls nobody. Steps: docs/DEMO_TOMORROW.md.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT=8766
CF="$(command -v cloudflared || echo data/bin/cloudflared)"
[ -x "$CF" ] || { echo "cloudflared is missing (about 40 MB): see docs/DEMO_TOMORROW.md, Twilio, step 5"; exit 1; }
set -a; source .env; set +a
[ "${#TWILIO_STREAM_KEY}" -ge 16 ] 2>/dev/null || { echo "Set TWILIO_STREAM_KEY in .env (docs/DEMO_TOMORROW.md, Twilio, step 4)"; exit 1; }
[ -n "${TELEPHONY_ALLOWED_CALLERS:-}" ] || { echo "Set TELEPHONY_ALLOWED_CALLERS in .env"; exit 1; }
export TELEPHONY_ONLY=1 DEV_MODE=0 REAL_CSP_CALLS=0 CLAUDE_CLI_SPARE=1 CLAUDE_CLI_TIMEOUT=9 RECORDINGS_PAUSE=1 LLM_PROVIDER=claude-code
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port $PORT > data/logs/twilio_app.log 2>&1 & APP=$!
"$CF" tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" > data/logs/twilio_tunnel.log 2>&1 & TUN=$!
trap 'kill $APP $TUN 2>/dev/null' EXIT
HOST=""
for _ in $(seq 1 40); do
  HOST=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' data/logs/twilio_tunnel.log | head -1 || true); [ -n "$HOST" ] && break; sleep 1
done
[ -n "$HOST" ] || { echo "No tunnel address: see data/logs/twilio_tunnel.log"; exit 1; }
echo "Put this line in .env, and leave this window open during the call:"
echo "TELEPHONY_PUBLIC_WSS=${HOST/https:/wss:}"
wait
