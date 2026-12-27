"""The WhatsApp fallback rehearsed without WhatsApp: the real app and the real virtual cable, with a synthetic caller who
speaks into the cable where WhatsApp's sound would come out and listens where WhatsApp's microphone would be.

    .venv/bin/python -m evals.cable_rehearsal        # about 1 minute; silent on the laptop's speaker; calls nobody
"""
import asyncio
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import time

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
PORT, CABLE = 8011, str(ROOT / "scripts/whatsapp_cable.sh")
LINES = ["हाँ जी, बोल रहा हूँ", "मेरा wallet से withdrawal का पैसा bank में नहीं आया", "हाँ, wallet से कट गया"]


async def talk():
    import httpx
    import websockets
    from evals.voice_sim import caller_voice
    said = [await caller_voice(x) for x in LINES]
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{PORT}", timeout=30) as c:
        for _ in range(60):
            try:
                if (await c.get("/healthz")).status_code == 200:
                    break
            except httpx.HTTPError:
                await asyncio.sleep(0.5)
        con = sqlite3.connect(os.environ["EKO_DB_PATH"])
        csp = con.execute("SELECT id FROM csps WHERE csp_code='TST01004'").fetchone()[0]
        r = (await c.post("/api/calls", json={"direction": "outbound", "purpose": "support", "lang": "hi", "csp_id": csp,
                                              "brain": "claude-code", "flow": "full"})).json()
    ear = await asyncio.create_subprocess_exec("parec", "--device=eko_mic", "--format=s16le", "--rate=16000", "--channels=1",
                                               stdout=asyncio.subprocess.PIPE)
    heard, loud_at = bytearray(), [0.0]

    async def listen():
        while b := await ear.stdout.read(3200):
            heard.extend(b)
            if np.abs(np.frombuffer(b[:len(b) // 2 * 2], "<i2").astype(int)).max() > 600:
                loud_at[0] = time.time()
    ears, events = asyncio.ensure_future(listen()), []
    async with websockets.connect(f"ws://127.0.0.1:{PORT}/api/voice/{r['call_id']}?line=cable") as ws:
        async def read():
            async for m in ws:
                if isinstance(m, str) and (e := json.loads(m))["type"] != "level":
                    events.append(e)
        reader = asyncio.ensure_future(read())

        async def agent_done(n):
            """n answers so far, and the cable has been quiet for 1.2 s."""
            end = time.time() + 25
            while time.time() < end and not (sum(e["type"] == "reply" for e in events) >= n and loud_at[0] and time.time() - loud_at[0] > 1.2):
                await asyncio.sleep(0.05)
        for i, pcm in enumerate(said):
            await agent_done(i)
            p = await asyncio.create_subprocess_exec("pacat", "--playback", "--device=eko_caller", "--format=s16le", "--rate=16000",
                                                     "--channels=1", stdin=asyncio.subprocess.PIPE)
            await p.communicate(pcm)
        await agent_done(len(said))
        await ws.send(json.dumps({"type": "hangup"}))
        await asyncio.sleep(2)
        reader.cancel()
    ear.kill()
    ears.cancel()
    replies = [e for e in events if e["type"] == "reply"]
    for e in events:
        if e["type"] == "caller":
            print("  heard:", e["text"])
        elif e["type"] == "reply":
            print("  agent:", e["res"]["reply"])
        elif e["type"] == "timing":
            print(f"         first sound {e.get('first_sound_ms')} ms, answer {e.get('answer_ms')} ms")
        elif e["type"] in ("error", "unclear", "silence", "interrupted"):
            print("  !", {k: v for k, v in e.items() if k != "res"})
    row = con.execute("SELECT outcome, card_id, recording_path FROM calls WHERE id=?", (r["call_id"],)).fetchone()
    from app import voice
    try:
        text = (await voice.hear(bytes(heard[:16000 * 2 * 9]), "hi"))[0]
    except Exception as e:
        text = repr(e)
    checks = {"the caller hears the agent (its greeting, transcribed from WhatsApp's microphone)": "Eko" in text or "एको" in text or "इको" in text,
              "the agent hears the caller (every line answered)": len(replies) >= len(LINES), "right use case": row[1] == "withdrawal_not_received",
              "call logged with a recording": bool(row[0] and row[2])}
    print("  WhatsApp's microphone heard:", text[:160])
    for k, ok in checks.items():
        print("OK    " if ok else "FAILED", k)
    return all(checks.values())


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="cable_"))
    with sqlite3.connect(f"file:{ROOT}/data/eko_agent.db?mode=ro", uri=True) as a, sqlite3.connect(tmp / "t.db") as b:
        a.backup(b)
    os.environ["EKO_DB_PATH"] = str(tmp / "t.db")
    from dotenv import load_dotenv
    load_dotenv()
    env = {**os.environ, "DEV_MODE": "1", "REAL_CSP_CALLS": "0", "CLAUDE_CLI_SPARE": "1", "CLAUDE_CLI_TIMEOUT": "9", "RECORDINGS_PAUSE": "1",
           "TTS_WARM": "0", "LLM_PROVIDER": "claude-code"}
    was_up = subprocess.run("pactl list short sinks | grep -qw eko_agent", shell=True).returncode == 0
    if not was_up:
        subprocess.run([CABLE, "up", "quiet"], check=True, stdout=subprocess.DEVNULL)
    app = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning"],
                           cwd=ROOT, env=env, stdout=open(ROOT / "data/logs/cable_rehearsal.log", "w"), stderr=subprocess.STDOUT)
    try:
        ok = asyncio.run(asyncio.wait_for(talk(), 150))
    finally:
        app.terminate()
        app.wait(10)
        if not was_up:
            subprocess.run([CABLE, "down"], stdout=subprocess.DEVNULL)
    sys.exit(not ok)


if __name__ == "__main__":
    main()
