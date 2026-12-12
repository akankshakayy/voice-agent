#!/usr/bin/env bash
# Phone calls with the Claude CLI brain: run Sahayak on this laptop and give Knowlarity a public wss:// URL through a
# Cloudflare quick tunnel. See docs/KNOWLARITY_TELEPHONY.md ("Running from the laptop").
#
#   scripts/phone_tunnel.sh            # app on :8765 + tunnel; prints the wss URL to register with Knowlarity
#
# Safety: TELEPHONY_ONLY=1 lets tunnelled requests reach only /telephony/* and /healthz (never the dashboards or the
# dev-mode admin bypass); calls reach the agent only from TELEPHONY_ALLOWED_CALLERS; outbound stays off unless
# TELEPHONY_OUTBOUND=1 is set in .env; REAL_CSP_CALLS stays off.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8765}"
command -v cloudflared >/dev/null || {
  echo "cloudflared is not installed. Install it (no account needed for a quick tunnel):"
  echo "  https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
  exit 1; }
set -a; source .env; set +a
[ -n "${KNOWLARITY_WS_KEY:-}" ] || { echo "Set KNOWLARITY_WS_KEY in .env (a long random string)"; exit 1; }
[ -n "${TELEPHONY_ALLOWED_CALLERS:-}" ] || { echo "Set TELEPHONY_ALLOWED_CALLERS in .env (your own number only)"; exit 1; }
[ "${REAL_CSP_CALLS:-0}" = "0" ] || { echo "REAL_CSP_CALLS must stay off"; exit 1; }
LOG=data/logs; mkdir -p "$LOG"
TELEPHONY_ONLY=1 DEV_MODE=0 LLM_PROVIDER="${LLM_PROVIDER:-claude-code}" \
  .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" > "$LOG/phone_app.log" 2>&1 &
APP=$!
trap 'kill $APP $TUN 2>/dev/null' EXIT
cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" > "$LOG/phone_tunnel.log" 2>&1 &
TUN=$!
for _ in $(seq 1 60); do
  HOST=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' "$LOG/phone_tunnel.log" | head -1 || true)
  [ -n "$HOST" ] && break; sleep 1
done
[ -n "${HOST:-}" ] || { echo "No tunnel URL; see $LOG/phone_tunnel.log"; exit 1; }
WSS="${HOST/https:/wss:}"
echo "Tunnel up. Knowlarity stream URL (keep it secret):"
echo "  $WSS/telephony/knowlarity/<KNOWLARITY_WS_KEY>"
echo "For outbound calls set TELEPHONY_PUBLIC_WSS=$WSS in .env and restart this script."
echo "Ctrl-C stops the app and the tunnel."
wait
