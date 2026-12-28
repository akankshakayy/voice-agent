"""Simulated phone calls in real time: a caller with a synthetic voice talks to the agent through app/voice.py, the same
engine the console, the WhatsApp cable and Twilio use. Real speech-to-text, brain and voice. Test CSPs only.

A script is a list of steps; each waits for the agent to finish speaking unless it says otherwise:
  "text"                      say it
  ("over", "text", 1.0)       say it 1.0 s after the agent starts speaking (backchannel or interruption)
  ("pause", "a", 1.0, "b")    say a, stop for 1.0 s, say b (hesitation inside one turn)
  ("noise_voice", 1.5)        a voice with no words in it
  ("noise", 1.5)              shop noise, no words          ("quiet", 6)   say nothing for 6 s
  ("hangup",)                 the line drops
"""
import asyncio
import collections
import os
import time

import numpy as np

from app import agent, db, voice

CALLER_VOICE = {"m": "hi-IN-MadhurNeural", "en": "en-IN-PrabhatNeural"}
STEP = voice.BLOCK / voice.RATE
_audio: dict = {}


async def caller_voice(text: str) -> bytes:
    """Kept on disk (data/demo_tests/caller_voice), so a bad network cannot stop a test."""
    import hashlib
    from app import tts
    f = os.path.join(voice.ROOT, "data", "demo_tests", "caller_voice", hashlib.sha1(text.encode()).hexdigest()[:20] + ".pcm")
    if text not in _audio and os.path.exists(f):
        with open(f, "rb") as fh:
            _audio[text] = fh.read()
    for i in range(4):
        if text in _audio:
            break
        try:
            raw = await asyncio.wait_for(tts._make(text, CALLER_VOICE["m"]) if i % 2 == 0 else asyncio.to_thread(voice._sarvam_voice, text, "hi"), 15)
            _audio[text] = voice._trim(await voice._decode(raw))
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "wb") as fh:
                fh.write(_audio[text])
        except Exception:
            if i == 3:
                raise
            await asyncio.sleep(1)
    return _audio[text]


def noise(seconds: float, level=500, seed=1) -> bytes:
    """Shop murmur: low-passed noise with slow swells."""
    n = int(seconds * voice.RATE)
    x = np.convolve(np.random.default_rng(seed).normal(0, 1, n), np.ones(12) / 12, "same")
    x *= (0.6 + 0.4 * np.sin(np.arange(n) / voice.RATE * 7)) * level / (x.std() + 1e-9)
    return np.clip(x, -32000, 32000).astype("<i2").tobytes()


class SimLine:
    def __init__(self):
        self.events, self.t0 = [], time.time()
        self.new_reply = asyncio.Event()

    async def send(self, pcm):
        pass

    async def clear(self):
        pass

    async def event(self, e):
        if e["type"] == "level":
            return
        self.events.append({"at": round(time.time() - self.t0, 2), **{k: v for k, v in e.items() if k != "res"},
                            **({"reply": e["res"]["reply"], "error": (e["res"].get("turn") or {}).get("error")} if "res" in e else {})})
        if e["type"] in ("reply", "silence", "unclear", "ended"):
            self.new_reply.set()


async def call(script, *, direction="inbound", purpose="support", csp="TST01004", brain="claude-code:haiku", next_line=None,
               background=0, max_s=150) -> dict:
    """script: list of steps, or None with next_line(convo) -> text | None for a caller who answers freely."""
    csp_id = db.q("SELECT id FROM csps WHERE csp_code=?", (csp,), one=True)["id"]
    for s in script or []:                               # the caller's voice is made before the call, not during it
        for t in ([s] if isinstance(s, str) else [x for x in s[1:] if isinstance(x, str)]):
            await caller_voice(t)
    r = await asyncio.to_thread(agent.start_call, direction, None, purpose, None, "hi", csp_id, brain, "full")
    cid, line = r["call_id"], SimLine()
    v = voice.VoiceCall(line, cid)
    mic: collections.deque = collections.deque()
    v.start(r["reply"])
    stop = asyncio.Event()

    async def clock():
        """Both directions in real time, like a phone line."""
        n, t0, buf = 0, time.perf_counter(), b""
        bg = noise(20, background) if background else None
        while not v.ended and not stop.is_set():
            buf = mic.popleft() if mic else b"\0" * voice.BLOCK * 2
            if bg:
                o = (n * voice.BLOCK * 2) % (len(bg) - voice.BLOCK * 2)
                buf = np.clip(np.frombuffer(buf, "<i2").astype(np.int32) + np.frombuffer(bg[o:o + voice.BLOCK * 2], "<i2"),
                              -32768, 32767).astype("<i2").tobytes()
            await v.feed(buf)
            n += 1
            await asyncio.sleep(max(0, t0 + n * STEP - time.perf_counter()))

    def put(pcm):
        size = voice.BLOCK * 2
        for i in range(0, len(pcm), size):
            mic.append(pcm[i:i + size].ljust(size, b"\0"))

    async def wait_agent():
        """Until the agent has answered and finished speaking."""
        while v.speaking() and not v.ended:
            await asyncio.sleep(0.03)

    async def caller():
        steps = list(script or [])
        first = True
        while not v.ended:
            if next_line and not steps:
                convo = db.q("SELECT role, text FROM turns WHERE call_id=? ORDER BY id", (cid,))
                thinking = asyncio.ensure_future(asyncio.to_thread(next_line, convo))    # starts while the agent is still speaking
                while not thinking.done():               # a slow test caller is not a silent one (edge:silence tests that)
                    v.idle_since = None
                    await asyncio.sleep(0.05)
                text = thinking.result()
                if text is None:
                    await wait_agent()
                    break
                steps = [text]
            if not steps:
                break
            s = steps.pop(0)
            kind = s[0] if isinstance(s, tuple) else "say"
            pcm = await caller_voice(s if kind == "say" else s[1]) if kind in ("say", "over", "pause") else b""
            pcm_b = await caller_voice(s[3]) if kind == "pause" else b""
            line.new_reply.clear()
            if kind == "over":
                while not v.speaking() and not v.ended:
                    await asyncio.sleep(0.03)
                await asyncio.sleep(s[2])
                put(pcm)
                await asyncio.sleep(len(pcm) / 32000 + 0.1)
                if len(steps) and isinstance(steps[0], tuple) and steps[0][0] == "over":
                    continue
                if voice.tt.is_backchannel(s[1]) or voice.tt.is_presence(s[1]):
                    continue
            else:
                await wait_agent()
                if v.ended:
                    break
                await asyncio.sleep(0.35)
                if kind == "quiet":
                    await asyncio.sleep(s[1])
                    continue
                if kind == "hangup":
                    break
                if kind == "noise_voice":                # speech with no words in it: a voice played backwards, chopped
                    x = np.frombuffer(await caller_voice("कल सुबह दुकान पर गया था मैं"), "<i2")
                    pcm = x[::-1][:int(s[1] * voice.RATE)].tobytes()
                if kind == "noise":
                    pcm = noise(s[1], 6000)
                put(pcm)
                if kind == "pause":
                    put(b"\0" * int(s[2] * voice.RATE) * 2)
                    put(pcm_b)
                await asyncio.sleep(len(mic) * STEP)
            first = False
            try:
                await asyncio.wait_for(line.new_reply.wait(), 25)
            except asyncio.TimeoutError:
                line.events.append({"type": "sim", "message": f"no reply within 25 s to: {s}"})
            await asyncio.sleep(0.1)
        await wait_agent()
        stop.set()

    try:
        await asyncio.wait_for(asyncio.gather(clock(), caller()), max_s)
    except asyncio.TimeoutError:
        line.events.append({"type": "sim", "message": f"stopped after {max_s} s"})
    ended_by_agent = v.ended
    await v.close()
    c = db.q("SELECT * FROM calls WHERE id=?", (cid,), one=True)
    t = db.q("SELECT category, escalated, summary FROM tickets WHERE call_id=? ORDER BY id", (cid,))
    return {"call_id": cid, "outcome": c["outcome"], "card": c["card_id"], "slots": c["slots_json"], "open_items": c["open_items_json"],
            "ended_by_agent": ended_by_agent, "tickets": t, "events": line.events, "timing": v.turns,
            "convo": [{"who": x["role"], "text": x["text"]} for x in
                      db.q("SELECT role, text FROM turns WHERE call_id=? ORDER BY id", (cid,))]}


def setup():
    """Scratch database, warm sessions. Call before importing anything that opens the database."""
    from dotenv import load_dotenv
    load_dotenv()
    os.environ.update(CLAUDE_CLI_SPARE="1", CLAUDE_CLI_TIMEOUT="9", CALL_NOTES_LLM="0", VOICE_STT_BACKUP="0", TTS_WARM="0", RECORDINGS_PAUSE="1")
