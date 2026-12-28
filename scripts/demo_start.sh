#!/usr/bin/env bash
# Start the agent for a live call from this laptop. Steps: docs/DEMO_TOMORROW.md.
#   check   test every part first (brain, hearing, voice, network, disk); starts nothing, calls nobody
#   run     start the call console on http://localhost:8000/call (Ctrl-C stops it)
set -uo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8000}"
set -a; source .env; set +a
export DEMO_SCOPE="${DEMO_SCOPE-1}" DEMO_DOCUMENT="${DEMO_DOCUMENT-agreement}"   # the five playbooks of app/cards/demo.json; DEMO_SCOPE=0: the full agent
export VOICE_NAME="${VOICE_NAME-}"   # empty: Swara (Microsoft Edge); sarvam:priya|ritu|neha|pooja|simran|kavya
export ONE_REAL_CSP="${ONE_REAL_CSP-data/one_real_csp.json}"   # private: the one real CSP cleared for today (app/one_real.py); no file = none
export DEV_MODE=1 REAL_CSP_CALLS=0 CLAUDE_CLI_SPARE=1 CLAUDE_CLI_TIMEOUT=9 RECORDINGS_PAUSE=1 LLM_PROVIDER=claude-code

if [ "${1:-run}" = "check" ]; then
  exec .venv/bin/python - <<'P'
import asyncio, os, shutil, subprocess, time
from app import db, voice
bad = 0
def show(name, ok, note=""):
    global bad
    bad += not ok
    print("OK    " if ok else "FAILED", name, note, flush=True)
def timed(fn):
    t = time.time()
    try: return fn(), time.time() - t, ""
    except Exception as e: return None, time.time() - t, repr(e)[:120]
show("test CSP TST01004 is in the database", bool(db.q("SELECT 1 FROM csps WHERE csp_code='TST01004' AND source='synthetic'")))
show("voice detector", type(voice.make_vad()).__name__ == "SileroVad", "(otherwise loudness is used)")
mic = subprocess.run(["pactl", "get-source-mute", "@DEFAULT_SOURCE@"], capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"}).stdout
show("microphone is on (Plan B needs it)", "no" in mic.lower(), "" if "no" in mic.lower() else "MUTED: switch it on in Settings > Sound")
try:
    n = asyncio.run(voice.warm())
    left = asyncio.run(voice.warm())
    show("fixed phrases and card questions are saved as audio", not left, f"{n - left} made now" + (f", {left} still missing: run check again" if left else ""))
except Exception as e:
    show("fixed phrases and card questions are saved as audio", False, repr(e)[:100])
show("disk space", shutil.disk_usage(".").free > 2e9, f"{shutil.disk_usage('.').free / 1e9:.0f} GB free")
r, s, e = timed(lambda: subprocess.run(["claude", "-p", "Say ok", "--model", "haiku"], capture_output=True, text=True, timeout=40, cwd="/tmp"))
show("brain (Claude CLI)", bool(r and r.returncode == 0 and r.stdout.strip()), e or f"{s:.1f} s including start-up")
line = f"मेरा wallet से withdrawal का पैसा bank में नहीं आया"
pcm, s, e = timed(lambda: asyncio.run(voice._first_voice(line, "hi", voice.voice_name("hi"))))
show("voice", bool(pcm), e or f"{s:.1f} s")
if pcm:
    pcm = asyncio.run(voice._decode(pcm))
    ts = []
    for i in range(3):
        r, s, e = timed(lambda: asyncio.run(voice.hear(pcm, "hi"))); ts.append(s)
        if not r: break
    show("hearing", bool(r and "withdrawal" in r[0].lower() or r and "विड्रॉ" in r[0]), e or f"heard: {r[0]} ({r[1]}, slowest of 3: {max(ts):.1f} s)")
    show("network speed", max(ts) < 2.5, "" if max(ts) < 2.5 else "slow: use the phone hotspot")
print("\nReady." if not bad else f"\n{bad} problem(s): see docs/DEMO_TOMORROW.md, 'If something fails'.")
raise SystemExit(bool(bad))
P
fi
if curl -s -m 2 "http://127.0.0.1:$PORT/healthz" >/dev/null; then echo "Something already runs on port $PORT: open http://localhost:$PORT/call"; exit 1; fi
echo "Open http://localhost:$PORT/call . Ctrl-C here stops the agent."
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
