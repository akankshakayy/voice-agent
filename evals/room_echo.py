"""Plan B on the real laptop: the agent speaks through the loudspeaker, the microphone listens, nobody else talks.
Does it interrupt itself? Harder than the real call: the browser also removes echo, this does not. No audio is kept.

    python -m evals.room_echo           (30 seconds; the microphone must be on)
"""
import asyncio
import os
import sqlite3
import sys
import tempfile
import time

LINES = ["धन्यवाद Shabana जी। बताइए, मैं आपकी क्या मदद कर सकती हूँ?", "समझ गई जी। क्या पैसा वॉलेट से कट गया है?",
         "कृपया OTP share न करें जी। OTP, PIN, password, आधार या bank details किसी को मत बताइए, Eko यह call पर कभी नहीं माँगता।"]


async def main():
    import numpy as np
    from app import agent, db, voice
    names = sys.argv[1:3] if len(sys.argv) > 2 else None      # another microphone and loudspeaker, e.g. echo-cancelled ones
    fmt = ["--format=s16le", f"--rate={voice.RATE}", "--channels=1", "--latency-msec=40"]
    mic = await asyncio.create_subprocess_exec("parec", *fmt, *([f"--device={names[0]}"] if names else []), stdout=asyncio.subprocess.PIPE)
    out = await asyncio.create_subprocess_exec("pacat", *fmt, *([f"--device={names[1]}"] if names else []), stdin=asyncio.subprocess.PIPE)
    events, loud = [], {"quiet": [], "speaking": []}

    class Line:
        async def send(self, pcm):
            out.stdin.write(pcm)

        async def clear(self):
            pass

        async def event(self, e):
            if e["type"] not in ("level", "timing"):
                events.append((round(v.clock, 1), e["type"], str(e.get("text") or e.get("heard") or e.get("message") or "")[:80]))
    csp = db.q("SELECT id FROM csps WHERE csp_code='TST01004'", one=True)["id"]
    r = await asyncio.to_thread(agent.start_call, "inbound", None, "support", None, "hi", csp, "rules", "full")
    v = voice.VoiceCall(Line(), r["call_id"])
    v._wrap_up = lambda: agent.hangup(r["call_id"])          # no recording of the room
    v._check_silence = lambda: None
    v.start(r["reply"])
    todo, t0, free = list(LINES), time.time(), 0
    while time.time() - t0 < 40:
        block = await mic.stdout.readexactly(voice.BLOCK * 2)
        x = np.frombuffer(block, "<i2").astype(float) / 32768
        loud["speaking" if v.speaking() else "quiet"].append(float(np.sqrt(np.mean(x ** 2))))
        await v.feed(block)
        free = 0 if v.speaking() else free + 1
        if free > 45:                                       # 1.5 s of quiet: the next line
            if not todo:
                break
            v.say(todo.pop(0))
            free = 0
    await v.close()
    mic.kill()
    out.kill()
    m = {k: float(np.median(s)) if s else 0 for k, s in loud.items()}
    kinds = [k for _, k, _ in events]
    print(f"lines spoken: {len(LINES) + 1 - len(todo)} of {len(LINES) + 1}; microphone level: agent speaking {m['speaking']:.4f}, quiet {m['quiet']:.4f}")
    print(f"agent interrupted itself: {kinds.count('interrupted')}; took its own voice for the caller: {kinds.count('caller')}; echo recognised: {kinds.count('own_voice')}")
    for e in events:
        if e[1] in ("interrupted", "own_voice", "error", "unclear", "listening"):      # what others in the room said is not printed
            print("  ", *e)


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    with tempfile.TemporaryDirectory() as tmp:
        a, b = sqlite3.connect("file:data/eko_agent.db?mode=ro", uri=True), sqlite3.connect(os.path.join(tmp, "t.db"))
        a.backup(b)
        b.close()
        os.environ.update(EKO_DB_PATH=os.path.join(tmp, "t.db"), CALL_NOTES_LLM="0", VOICE_STT_BACKUP="0", LLM_PROVIDER="rules")
        asyncio.run(main())
