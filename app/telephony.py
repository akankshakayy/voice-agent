"""Real phone calls through Knowlarity voice streaming.

Knowlarity opens a websocket to us for each call: a JSON start frame (uuid, sample_rate, from, to, metadata.call_type),
then the caller's audio as raw 16-bit PCM. We answer with base64 WAV in `playAudio` JSON and hang up with
`textContent: "asr_disconnect=true"`. The format comes from a third-party guide (Verloop, Aug 2025) and must be
confirmed with Knowlarity. The agent itself (start_call / handle_turn / hangup) is the same one the browser uses.

    KNOWLARITY_WS_KEY=<long random>      # secret part of the URL registered with Knowlarity
    TELEPHONY_ALLOWED_CALLERS=98xxxxxxxx,...   # only these callers reach the agent while testing; empty = nobody
    KNOWLARITY_API_TOKEN / KNOWLARITY_API_KEY / KNOWLARITY_API_BASE   # for `register`

    .venv/bin/python -m app.telephony register --number +9180... --url wss://host/telephony/knowlarity/<key>
    .venv/bin/python -m app.telephony simulate turn1.wav turn2.wav --url ws://localhost:8000/telephony/knowlarity/<key>
    .venv/bin/python -m app.telephony report
"""
import argparse
import asyncio
import base64
import hmac
import io
import json
import logging
import os
import subprocess
import time
import wave

import numpy as np

from . import agent, sarvam, stt, tts

log = logging.getLogger(__name__)

RATE = int(os.environ.get("TELEPHONY_SAMPLE_RATE", "16000"))
FRAME_MS = 20
SPEECH_RMS = float(os.environ.get("TELEPHONY_VAD_RMS", "350"))
END_SILENCE_MS = int(os.environ.get("TELEPHONY_END_SILENCE_MS", "700"))
MIN_SPEECH_MS = 250
MAX_UTTERANCE_MS = 20_000
FILLER_AFTER_S = float(os.environ.get("TELEPHONY_FILLER_AFTER_S", "1.5"))
FILLER = {"hi": "जी, एक सेकंड।", "en": "One moment, please."}
METRICS = os.path.join("data", "logs", "telephony_turns.jsonl")


def key_ok(key: str) -> bool:
    want = os.environ.get("KNOWLARITY_WS_KEY", "")
    return bool(want) and hmac.compare_digest(key.encode(), want.encode())


def caller_allowed(number: str | None) -> bool:
    allowed = {n.strip()[-10:] for n in os.environ.get("TELEPHONY_ALLOWED_CALLERS", "").split(",") if n.strip()}
    digits = "".join(ch for ch in (number or "") if ch.isdigit())
    return bool(digits) and digits[-10:] in allowed


class Utterances:
    """Cuts the caller's audio into utterances: speech, then END_SILENCE_MS of quiet. The quiet level follows the
    line's own background noise, so a noisy shop does not count as speech."""

    def __init__(self, rate: int = RATE):
        self.frame_bytes = rate * 2 * FRAME_MS // 1000
        self.rate = rate
        self.buf = b""
        self.speech = bytearray()
        self.in_speech = False
        self.voiced_ms = self.quiet_ms = 0
        self.noise = SPEECH_RMS / 3

    def reset(self):
        self.buf, self.speech, self.in_speech, self.voiced_ms, self.quiet_ms = b"", bytearray(), False, 0, 0

    def feed(self, pcm: bytes) -> list[bytes]:
        self.buf += pcm
        done = []
        while len(self.buf) >= self.frame_bytes:
            frame, self.buf = self.buf[:self.frame_bytes], self.buf[self.frame_bytes:]
            rms = float(np.sqrt(np.mean(np.frombuffer(frame, dtype="<i2").astype(np.float32) ** 2)))
            loud = rms > max(SPEECH_RMS, self.noise * 3)
            if not self.in_speech:
                self.noise = 0.95 * self.noise + 0.05 * rms if not loud else self.noise
                if loud:
                    self.in_speech, self.voiced_ms, self.quiet_ms = True, FRAME_MS, 0
                    self.speech = bytearray(frame)
                continue
            self.speech += frame
            if loud:
                self.voiced_ms += FRAME_MS
                self.quiet_ms = 0
            else:
                self.quiet_ms += FRAME_MS
            too_long = len(self.speech) * 1000 // (self.rate * 2) >= MAX_UTTERANCE_MS
            if self.quiet_ms >= END_SILENCE_MS or too_long:
                if self.voiced_ms >= MIN_SPEECH_MS:
                    done.append(bytes(self.speech))
                self.speech, self.in_speech = bytearray(), False
        return done


def wav_bytes(pcm: bytes, rate: int = RATE) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()


def transcribe(pcm: bytes, lang: str) -> tuple[str, str]:
    """(text, engine). Sarvam first: it won the transcription test on Eko calls."""
    audio = wav_bytes(pcm)
    code = "en-IN" if lang == "en" else "hi-IN"
    if sarvam.available():
        try:
            return sarvam.transcribe_clip(audio, code), "sarvam"
        except Exception as e:
            log.warning("Sarvam live transcription failed, using Groq: %s", e)
    if stt.available():
        return stt.transcribe(audio, "turn.wav", code), "groq"
    raise RuntimeError("No speech-to-text configured (SARVAM_API_KEY or GROQ_API_KEY)")


async def speech(text: str, lang: str) -> tuple[bytes, float]:
    """Reply text -> (WAV at the line's rate, seconds of audio)."""
    voice = "en-IN" if lang == "en" else "hi-IN"
    try:
        mp3 = await tts.synthesize(text, voice)
    except Exception as e:   # a dropped reply leaves the caller in silence; one retry covers network blips
        log.warning("Voice generation failed, retrying once: %s", e)
        mp3 = await tts.synthesize(text, voice)
    proc = await asyncio.create_subprocess_exec(
        stt.ffmpeg() or "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-ac", "1", "-ar", str(RATE),
        "-f", "s16le", "pipe:1", stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    pcm, _ = await proc.communicate(mp3)
    return wav_bytes(pcm), len(pcm) / (RATE * 2)


def _record(row: dict):
    os.makedirs(os.path.dirname(METRICS), exist_ok=True)
    with open(METRICS, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


class KnowlarityCall:
    """One phone call. While the agent speaks, the caller's audio is ignored (Knowlarity documents no way to stop our
    audio mid-play). While it is only thinking, what the caller says is kept and answered next."""

    def __init__(self, ws):
        self.ws = ws
        self.cut = Utterances()
        self.call_id = None
        self.lang = "hi"
        self.busy_until = 0.0
        self.busy = False
        self.ended = False
        self.uuid = None
        self.pending: list[bytes] = []
        self.task = None

    async def play(self, wav: bytes, seconds: float):
        await self.ws.send_text(json.dumps({"type": "playAudio", "data": {
            "audioContentType": "wave", "audioContent": base64.b64encode(wav).decode()}}))
        self.busy_until = max(self.busy_until, time.time()) + seconds

    async def say(self, text: str):
        wav, secs = await speech(text, self.lang)
        await self.play(wav, secs)

    async def disconnect(self):
        await asyncio.sleep(max(0.0, self.busy_until - time.time()))
        await self.ws.send_text(json.dumps({"type": "playAudio", "data": {
            "audioContentType": "wave", "audioContent": "None", "textContent": "asr_disconnect=true"}}))
        self.ended = True

    async def start(self, meta: dict):
        self.uuid = meta.get("uuid")
        caller = meta.get("from")
        log.info("Knowlarity call %s from ...%s (%s)", self.uuid, str(caller)[-4:],
                 (meta.get("metadata") or {}).get("call_type"))
        if not caller_allowed(caller):
            await self.say("नमस्ते जी। यह सेवा अभी टेस्टिंग में है, कृपया अपने RM से बात करें। धन्यवाद।")
            await self.disconnect()
            return
        try:
            res = await asyncio.to_thread(agent.start_call, "inbound", phone=caller, lang="hi")
        except agent.RealCspBlocked:
            await self.say("नमस्ते जी। यह सेवा अभी टेस्टिंग में है, कृपया अपने RM से बात करें। धन्यवाद।")
            await self.disconnect()
            return
        self.call_id = res["call_id"]
        await self.say(res["reply"])

    async def turn(self, pcm: bytes):
        self.busy = True
        t_end = time.time()
        row = {"ts": t_end, "call_id": self.call_id, "uuid": self.uuid, "speech_s": round(len(pcm) / (RATE * 2), 2)}
        filler = asyncio.create_task(self._filler_later())
        try:
            text, row["stt"] = await asyncio.to_thread(transcribe, pcm, self.lang)
            row["stt_ms"] = round((time.time() - t_end) * 1000)
            if not text:
                row["skipped"] = "no words heard"
                return
            t = time.time()
            res = await asyncio.to_thread(agent.handle_turn, self.call_id, text)
            row["llm_ms"] = round((time.time() - t) * 1000)
            self.lang = (res.get("call") or {}).get("lang") or self.lang
            if res.get("reply"):
                t = time.time()
                wav, secs = await speech(res["reply"], self.lang)
                row["tts_ms"] = round((time.time() - t) * 1000)
                filler.cancel()
                await self.play(wav, secs)
            row["total_ms"] = round((time.time() - t_end) * 1000)
            row["filler"] = filler.done() and not filler.cancelled()
            if res.get("ended"):
                await self.disconnect()
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"[:300]
            log.exception("Telephony turn failed on call %s", self.call_id)
        finally:
            filler.cancel()
            _record(row)
            self.busy = False
            if self.pending and not self.ended:
                self._begin(b"".join(self.pending))

    def _begin(self, pcm: bytes):
        self.pending = []
        self.busy = True
        self.task = asyncio.create_task(self.turn(pcm))

    async def _filler_later(self):
        await asyncio.sleep(FILLER_AFTER_S)
        await self.say(FILLER.get(self.lang, FILLER["hi"]))

    async def run(self):
        from fastapi import WebSocketDisconnect
        try:
            while not self.ended:
                msg = await self.ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("text") is not None:
                    data = json.loads(msg["text"])
                    if self.call_id is None and ("uuid" in data or "from" in data):
                        await self.start(data)
                    continue
                pcm = msg.get("bytes") or b""
                if self.call_id is None or (not self.busy and time.time() < self.busy_until):
                    continue
                said = self.cut.feed(pcm)
                if said and self.busy:
                    self.pending += said
                elif said:
                    self._begin(b"".join(said))
        except WebSocketDisconnect:
            pass
        finally:
            while self.task and not self.task.done():
                await asyncio.gather(self.task, return_exceptions=True)
            if self.call_id:
                await asyncio.to_thread(agent.hangup, self.call_id)


# ---------------------------------------------------------------- command line
def register(number: str, url: str):
    import httpx
    base = os.environ.get("KNOWLARITY_API_BASE", "https://livestreamstaging1.knowlarity.com")
    r = httpx.post(f"{base}/knowlarity/update_wss_url", json={"data": {"number": number, "wss_url": url}}, timeout=30,
                   headers={"Authorization": os.environ["KNOWLARITY_API_TOKEN"],
                            "x-api-key": os.environ["KNOWLARITY_API_KEY"]})
    print(r.status_code, r.text[:500])


async def simulate(url: str, files: list[str], caller: str, wait: float = 25.0):
    """Plays Knowlarity's part: sends each file as one caller turn in real time and saves what the agent says."""
    import websockets
    out_dir = os.path.join("data", "logs", "telephony_sim", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    frame = RATE * 2 * FRAME_MS // 1000

    def pcm_of(path):
        return subprocess.run([stt.ffmpeg() or "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-ac", "1",
                               "-ar", str(RATE), "-f", "s16le", "pipe:1"], capture_output=True, check=True).stdout

    async with websockets.connect(url, max_size=None) as ws:
        await ws.send(json.dumps({"uuid": f"sim-{int(time.time())}", "sample_rate": RATE, "from": caller,
                                  "to": "sim", "campaign": None,
                                  "metadata": {"event": "websocket:connected", "call_type": "inbound"}}))
        n = 0

        async def listen(until_quiet: float):
            nonlocal n
            got_reply = False
            while True:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=until_quiet if got_reply else 60))
                except asyncio.TimeoutError:
                    return got_reply
                data = msg.get("data") or {}
                if "asr_disconnect" in (data.get("textContent") or ""):
                    print("agent hung up")
                    return None
                audio = base64.b64decode(data.get("audioContent") or "")
                n += 1
                path = os.path.join(out_dir, f"agent_{n:02d}.wav")
                with open(path, "wb") as f:
                    f.write(audio)
                secs = (len(audio) - 44) / (RATE * 2)
                print(f"{time.strftime('%H:%M:%S')} agent audio {secs:.1f}s -> {path}")
                await asyncio.sleep(secs)
                got_reply = True

        silence = b"\0" * frame
        if await listen(1.0) is None:
            return
        for path in files:
            pcm = pcm_of(path) + silence * (END_SILENCE_MS // FRAME_MS + 10)
            print(f"{time.strftime('%H:%M:%S')} caller says {path}")
            for i in range(0, len(pcm), frame):
                await ws.send(pcm[i:i + frame])
                await asyncio.sleep(FRAME_MS / 1000)
            keep_quiet = asyncio.create_task(_send_silence(ws, silence))
            result = await listen(wait)   # long enough that a filler is not taken for the whole reply
            keep_quiet.cancel()
            if result is None:
                return


async def _send_silence(ws, silence):
    while True:
        await ws.send(silence)
        await asyncio.sleep(FRAME_MS / 1000)


def report():
    rows = [json.loads(line) for line in open(METRICS, encoding="utf-8")] if os.path.exists(METRICS) else []
    done = [r for r in rows if "total_ms" in r]
    print(f"{len(rows)} turns, {len(done)} answered, {sum(1 for r in rows if 'error' in r)} errors, "
          f"{sum(1 for r in done if r.get('filler'))} needed the filler")
    for k in ("stt_ms", "llm_ms", "tts_ms", "total_ms"):
        v = sorted(r[k] for r in done if k in r)
        if v:
            print(f"  {k:9} median {v[len(v) // 2]:6} ms   worst {v[-1]:6} ms")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register")
    r.add_argument("--number", required=True)
    r.add_argument("--url", required=True)
    s = sub.add_parser("simulate")
    s.add_argument("files", nargs="+")
    s.add_argument("--url", required=True)
    s.add_argument("--caller", default=os.environ.get("TELEPHONY_ALLOWED_CALLERS", "").split(",")[0])
    s.add_argument("--wait", type=float, default=25.0, help="seconds of agent silence that end its reply")
    sub.add_parser("report")
    args = ap.parse_args()
    if args.cmd == "register":
        register(args.number, args.url)
    elif args.cmd == "simulate":
        asyncio.run(simulate(args.url, args.files, args.caller, args.wait))
    else:
        report()


if __name__ == "__main__":
    main()
