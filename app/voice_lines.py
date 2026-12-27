"""The audio lines a live call can run on (engine: app/voice.py).

browser   the console's microphone and speaker, over one websocket: 16 kHz 16-bit PCM both ways, JSON events to the page
cable     two PulseAudio virtual devices joined to a WhatsApp call on this laptop (docs/DEMO_TOMORROW.md); the page shows the
          transcript, the sound goes through the cable
"""
import asyncio
import json
import os
import shutil

from fastapi import WebSocketDisconnect

from . import agent, voice

CABLE_IN = os.environ.get("CABLE_IN", "eko_caller.monitor")    # what WhatsApp plays (the caller's voice)
CABLE_OUT = os.environ.get("CABLE_OUT", "eko_agent")           # what WhatsApp's microphone hears (the agent)
_live: set[int] = set()


class PageLine:
    """The browser page: audio (unless muted by the cable) and events."""

    def __init__(self, ws, audio=True):
        self.ws, self.audio, self.buf, self.gone = ws, audio, b"", False

    async def _tell(self, **kw):
        if not self.gone:
            try:
                await (self.ws.send_bytes(kw["b"]) if "b" in kw else self.ws.send_text(json.dumps(kw["j"], ensure_ascii=False)))
            except Exception:
                self.gone = True

    async def send(self, pcm):
        if self.audio:
            self.buf += pcm
            if len(self.buf) >= voice.BLOCK * 4:                 # 64 ms at a time
                out, self.buf = self.buf, b""
                await self._tell(b=out)

    async def clear(self):
        self.buf = b""
        await self._tell(j={"type": "clear"})

    async def event(self, e):
        await self._tell(j=e)


class CableLine(PageLine):
    """Agent audio into the cable, caller audio out of it."""

    def __init__(self, ws):
        super().__init__(ws, audio=False)
        self.play = self.rec = None

    async def open(self):
        if not (shutil.which("parec") and shutil.which("pacat")):
            raise RuntimeError("parec/pacat are missing (package pulseaudio-utils)")
        fmt = ["--format=s16le", f"--rate={voice.RATE}", "--channels=1", "--latency-msec=40"]
        self.play = await asyncio.create_subprocess_exec("pacat", "--playback", f"--device={CABLE_OUT}", *fmt,
                                                         "--client-name=EkoSahayak", stdin=asyncio.subprocess.PIPE)
        self.rec = await asyncio.create_subprocess_exec("parec", f"--device={CABLE_IN}", *fmt, "--client-name=EkoSahayak",
                                                        stdout=asyncio.subprocess.PIPE)
        await asyncio.sleep(0.3)
        if self.play.returncode is not None or self.rec.returncode is not None:
            raise RuntimeError("The WhatsApp cable is not set up: run scripts/whatsapp_cable.sh up")

    async def send(self, pcm):
        if self.play and self.play.returncode is None:
            self.play.stdin.write(pcm)

    async def close(self):
        for p in (self.play, self.rec):
            if p and p.returncode is None:
                p.kill()
                await p.wait()


async def serve(ws, call_id: int, greeting: str, lang: str, cable: bool):
    """Run one call until either side ends it. The page may send {"type": "text"} (typed line) or {"type": "hangup"}."""
    if call_id in _live:
        await ws.close(code=1008)
        return
    _live.add(call_id)
    line = CableLine(ws) if cable else PageLine(ws)
    call = voice.VoiceCall(line, call_id, lang)
    pump = None
    try:
        if cable:
            await line.open()

            async def from_cable():
                while not call.ended:
                    await call.feed(await line.rec.stdout.readexactly(voice.BLOCK * 2))
            pump = asyncio.ensure_future(from_cable())
        call.start(greeting)
        while not call.ended:
            get = asyncio.ensure_future(ws.receive())
            while not get.done() and not call.ended:
                await asyncio.wait({get}, timeout=0.2)
                if pump and pump.done() and not call.ended:
                    raise RuntimeError("The WhatsApp cable stopped sending audio")
            if not get.done():
                get.cancel()
                break
            msg = get.result()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                if not cable:
                    await call.feed(msg["bytes"])
            elif msg.get("text"):
                m = json.loads(msg["text"])
                if m.get("type") == "hangup":
                    break
                if m.get("type") == "text" and str(m.get("text") or "").strip():
                    await call.typed(str(m["text"])[:500])
    except WebSocketDisconnect:
        pass
    except Exception as e:
        voice.log.exception("Voice call %s failed", call_id)
        await line.event({"type": "error", "message": str(e)[:200]})
    finally:
        if pump:
            pump.cancel()
        if cable:
            await line.close()
        await call.close()
        _live.discard(call_id)
        await line.event({"type": "closed", "call": agent.public_call(call_id)})
