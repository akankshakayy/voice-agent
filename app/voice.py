"""A live voice conversation over any two-way audio line: the console's microphone, the WhatsApp cable, Twilio.

The line hands over the caller's audio (16 kHz, 16-bit mono) with feed(); for every block in, one block of the agent's
audio goes out. All waiting is counted on that audio clock, so the same code runs live and in tests.

One turn: caller pauses 0.3 s -> the piece is transcribed -> the brain starts at once (agent.prepare_turn, changes
nothing) -> the pause has lasted long enough for what was said (app/turntaking.py) -> a short "जी" plays -> the reply.
If the caller goes on talking before the reply starts, the prepared answer is thrown away and the words are joined.

A caller who starts to say an OTP, PIN, password or Aadhaar number is stopped at once, and that part never reaches the
recording: it is silence there. So is speech that could not be transcribed, because nobody can tell what was in it.

While the agent speaks: 0.6 s of continuous speech, or shorter words that are not just "हाँ/हम्म/जी", stop it at once.
"""
import asyncio
import collections
import difflib
import hashlib
import json
import logging
import os
import re
import threading
import time

import numpy as np

from . import agent, callflow, db, i18n, sarvam, stt, tts, turntaking as tt

log = logging.getLogger("eko.voice")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RATE, BLOCK = 16000, 512
BLOCK_MS = BLOCK * 1000 / RATE                 # 32 ms
SEGMENT_PAUSE_MS = 300                         # a pause this long: transcribe what we have
SILENCE_S = float(os.environ.get("VOICE_SILENCE_S", "5"))
HOLD_S = 30.0
EARLY_MS = 130                                 # transcription starts after this pause already; talking on throws it away
PEEK_MS = (1300, 2600, 4200, 6000, 8500, 11500, 15000, 19000)   # listen in on long speech: is it a secret?
HUSH_MS = 800                                  # after a secret: silence this long before listening again
TRIES = 2                                      # "can you hear me?" this often, then goodbye
FILLER_AFTER_S = 3.5
CALM_SURE_MS = 1500      # demo scope: this much speech over the agent is a real interruption
PEEK = os.environ.get("VOICE_PEEK", "1") == "1"
MODEL = os.path.join(ROOT, "data", "models", "silero_vad.onnx")
METRICS = os.path.join(ROOT, "data", "logs", "voice_turns.jsonl")
ACK = {"hi": ["जी।", "अच्छा जी।"], "en": ["Okay.", "I see."]}
_LEADING_ACK = re.compile("^(?:" + "|".join(re.escape(x) for v in tts.ACKS.values() for a in v if not a.startswith(("माफ़", "Sorry"))
                                        for x in dict.fromkeys((a, a.replace(" जी।", "।")))) + r")\s*")


# ---------------------------------------------------------------- hearing
class SileroVad:
    """Speech or not, per 32 ms block (Silero through sherpa-onnx: 0.6 MB, CPU)."""

    def __init__(self):
        import sherpa_onnx
        c = sherpa_onnx.VadModelConfig()
        c.silero_vad.model, c.silero_vad.threshold = MODEL, 0.5
        c.silero_vad.min_silence_duration, c.silero_vad.min_speech_duration = 0.1, 0.1
        c.silero_vad.window_size, c.sample_rate, c.num_threads = BLOCK, RATE, 1
        self.v = sherpa_onnx.VoiceActivityDetector(c, buffer_size_in_seconds=30)

    def __call__(self, x: np.ndarray) -> bool:
        self.v.accept_waveform(x)
        while not self.v.empty():
            self.v.pop()
        return self.v.is_speech_detected()


class EnergyVad:
    """Fallback when the model file is missing: loudness over the line's own noise."""

    def __init__(self):
        self.noise = 0.004

    def __call__(self, x: np.ndarray) -> bool:
        rms = float(np.sqrt(np.mean(x ** 2)))
        loud = rms > max(0.012, self.noise * 3)
        if not loud:
            self.noise = 0.95 * self.noise + 0.05 * rms
        return loud


def make_vad():
    try:
        return SileroVad()
    except Exception as e:
        log.warning("Silero voice detector unavailable (%s): using loudness", e)
        return EnergyVad()


_http = None


async def _small(wav: bytes) -> tuple[str, bytes, str]:
    """The caller's words as Opus: a tenth of the upload. Same transcripts, 0.8-1.3 s sooner on weak Wi-Fi (27 Dec)."""
    try:
        p = await asyncio.create_subprocess_exec(stt.ffmpeg() or "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-c:a", "libopus",
                                                 "-b:a", "24k", "-f", "ogg", "pipe:1", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        out, _ = await asyncio.wait_for(p.communicate(wav), 2)
        if len(out) > 200:
            return "turn.ogg", out, "audio/ogg"
    except Exception as e:
        log.warning("Audio not compressed: %r", e)
    return "turn.wav", wav, "audio/wav"


def _fix_words(text: str) -> str:
    """"RM" is often written down as "RN" or "आर एन", "OTP" as "OTT"; nobody on these calls means anything else."""
    text = re.sub(r"(?<![A-Za-z])(OTT|OTB|O\.T\.P\.?)(?![A-Za-z])", "OTP", text)
    return re.sub(r"(?<![A-Za-z])RN(?![A-Za-z])|(?<![\u0900-\u0963\u0966-\u097F])(आर ?एन|आरएम|आर एम)(?![\u0900-\u0963\u0966-\u097F])", "RM", text)


def _sarvam_hear(file: tuple[str, bytes, str], code: str) -> str:
    """Sarvam's live endpoint over one kept-open connection (a new one costs 0.2-0.5 s per sentence)."""
    global _http
    import httpx
    if _http is None:
        _http = httpx.Client(timeout=httpx.Timeout(8, connect=3), limits=httpx.Limits(keepalive_expiry=120))
    data = {"model": sarvam.CLIP_MODEL, "language_code": code if code != "auto" else "unknown"}
    if sarvam.CLIP_MODEL.startswith("saaras"):
        data["mode"] = sarvam.MODE
    r = _http.post(sarvam.CLIP_API, data=data, files={"file": file},
                   headers={"api-subscription-key": os.environ.get("SARVAM_API_KEY", "")})
    return (sarvam._check(r, "live transcription").get("transcript") or "").strip()


def open_line():
    """Connect to the speech service before the first sentence needs it (a new connection costs 0.2 to 1 s)."""
    global _http
    import httpx
    try:
        if _http is None:
            _http = httpx.Client(timeout=httpx.Timeout(8, connect=3), limits=httpx.Limits(keepalive_expiry=120))
        _http.get("https://api.sarvam.ai/")
    except Exception as e:
        log.warning("Speech service not reached before the call: %s", type(e).__name__)


async def hear(pcm: bytes, lang: str, backup: bool = True) -> tuple[str, str]:
    """(text, engine): Sarvam; no answer in 1.2 s: Sarvam once more; 1.2 s later Groq Whisper too. The first answer wins.
    Groq's free tier is 100 requests a day: never for listening in (backup=False) or for tests (VOICE_STT_BACKUP=0)."""
    from .telephony import wav_bytes
    file, code = await _small(wav_bytes(pcm)), {"en": "en-IN", "ask": "auto"}.get(lang, "hi-IN")
    jobs = []
    if sarvam.available():
        jobs += [("sarvam", lambda: _sarvam_hear(file, code))] * (2 if backup else 1)
    if stt.available() and (backup and os.environ.get("VOICE_STT_BACKUP", "1") == "1" or not jobs):
        jobs.append(("groq", lambda: stt.transcribe(file[1], file[0], code)))
    if not jobs:
        raise RuntimeError("No speech-to-text configured (SARVAM_API_KEY or GROQ_API_KEY)")
    running, err = {}, None
    while jobs or running:
        if jobs:
            name, fn = jobs.pop(0)
            running[asyncio.ensure_future(asyncio.to_thread(fn))] = name
        done, _ = await asyncio.wait(running, timeout=1.2 if jobs else 12, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            name = running.pop(t)
            if t.exception() is None:
                for late in running:                     # a slower copy may still fail: nobody needs to hear about it
                    late.add_done_callback(lambda f: f.cancelled() or f.exception())
                return _fix_words((t.result() or "").strip()), name
            err = t.exception()
            log.warning("%s transcription failed: %s", name, err)
        if not done and not jobs:
            break
    raise RuntimeError(f"Speech-to-text failed: {err or 'no answer in 12 s'}")


# ---------------------------------------------------------------- speaking
CACHE = os.path.join(ROOT, "data", "tts_cache")
_pcm: dict[tuple, bytes] = {}
_making: dict[tuple, asyncio.Future] = {}


def _cache_file(key) -> str:
    return os.path.join(CACHE, hashlib.sha1("|".join(key).encode()).hexdigest()[:20] + ".pcm")


async def _decode(audio: bytes) -> bytes:
    p = await asyncio.create_subprocess_exec(stt.ffmpeg() or "ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
                                             "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1",
                                             stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    out, _ = await p.communicate(audio)
    if not out:
        raise RuntimeError("voice audio could not be decoded")
    return out


def voice_name(lang: str) -> str:
    """VOICE_NAME=sarvam:<speaker> speaks with Sarvam's Indian voice; unset = Microsoft Edge's."""
    v = os.environ.get("VOICE_NAME", "")
    return v if v.startswith("sarvam:") and os.environ.get("SARVAM_API_KEY") else tts.VOICES["en-IN" if lang == "en" else "hi-IN"]


async def _own_voice_audio(text: str, lang: str, name: str) -> bytes:
    return await (asyncio.to_thread(_sarvam_voice, text, lang, name.split(":", 1)[1]) if name.startswith("sarvam:") else tts._make(text, name))


def _sarvam_voice(text: str, lang: str, speaker: str = "priya") -> bytes:
    import base64
    import httpx
    r = httpx.post("https://api.sarvam.ai/text-to-speech", timeout=15,
                   headers={"api-subscription-key": os.environ.get("SARVAM_API_KEY", "")},
                   json={"text": text, "target_language_code": "en-IN" if lang == "en" else "hi-IN", "model": "bulbul:v3",
                         "speaker": speaker, "speech_sample_rate": RATE})
    r.raise_for_status()
    return base64.b64decode(r.json()["audios"][0])


def _trim(pcm: bytes) -> bytes:
    """Edge pads each sentence with quiet (0.1 s before, up to 0.9 s after): dead air on a call."""
    x = np.abs(np.frombuffer(pcm, dtype="<i2").astype(np.int32))
    loud = np.flatnonzero(x > 250)
    if not len(loud):
        return pcm
    a, b = max(0, loud[0] - RATE // 50), min(len(x), loud[-1] + RATE // 6)
    return pcm[a * 2:b * 2]


class OfflineVoice(bytes):
    """Audio from this machine's own robotic voice: better than silence, never kept for later."""


_espeak = None
_espeak_lock = threading.Lock()


def _offline_voice(text: str, lang: str) -> bytes:
    """espeak-ng (comes with Ubuntu's screen reader): no network. Raises when it is not installed."""
    global _espeak
    import ctypes as C
    from .telephony import wav_bytes
    with _espeak_lock:
        if _espeak is None:
            lib = C.CDLL("libespeak-ng.so.1")
            rate = lib.espeak_Initialize(2, 200, None, 0)        # 2: hand the samples over, play nothing
            if rate <= 0:
                raise RuntimeError("espeak-ng could not start")
            _espeak = (lib, rate)
        lib, rate = _espeak
        out = []

        def got(wav, n, events):
            if wav and n > 0:
                out.append(C.string_at(wav, n * 2))
            return 0
        cb = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_int, C.c_void_p)(got)
        lib.espeak_SetSynthCallback(cb)
        if lib.espeak_SetVoiceByName(b"en" if lang == "en" else b"hi"):
            raise RuntimeError("espeak-ng has no Hindi voice")
        lib.espeak_SetParameter(1, 150, 0)                       # words per minute
        raw = text.encode()
        lib.espeak_Synth(C.c_char_p(raw), C.c_size_t(len(raw) + 1), 0, 1, 0, 1, None, None)
        lib.espeak_Synchronize()
    if not out:
        raise RuntimeError("espeak-ng made no sound")
    return OfflineVoice(wav_bytes(b"".join(out), rate))


async def _first_voice(text: str, lang: str, name: str) -> bytes:
    """Edge; no answer after 1.8 s: Edge again as well; after 3.5 s: Sarvam's voice as well;
    after 5 s: this machine's own voice, so the caller never waits in silence. The first one wins."""
    other = "sarvam:priya" if not name.startswith("sarvam:") else tts.VOICES["en-IN" if lang == "en" else "hi-IN"]
    plan = [(0.0, lambda: _own_voice_audio(text, lang, name)), (1.8, lambda: _own_voice_audio(text, lang, name)),
            (3.5, lambda: _own_voice_audio(text, lang, other)),
            (5.0, lambda: asyncio.to_thread(_offline_voice, text, lang))]
    t0, running, err = time.time(), set(), None
    try:
        while plan or running:
            if plan and (time.time() - t0 >= plan[0][0] or not running):
                running.add(asyncio.ensure_future(plan.pop(0)[1]()))
            left = max(0.02, plan[0][0] - (time.time() - t0)) if plan else 12
            done, running = await asyncio.wait(running, timeout=left, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t.exception() is None:
                    return t.result()
                err = t.exception()
            if not done and not plan:
                break
        raise RuntimeError(f"No voice service answered: {err or 'timed out'}")
    finally:
        for t in running:
            t.cancel()


async def voice_of(text: str, lang: str, keep: bool = False) -> bytes:
    """One sentence as audio. keep: a fixed phrase for the disk cache (only ever in the agent's own voice)."""
    from . import callflow
    text = callflow.polite(text)
    key = (voice_name(lang), text)
    if key in _pcm:
        return _pcm[key]
    if os.path.exists(f := _cache_file(key)):
        with open(f, "rb") as fh:
            _pcm[key] = fh.read()
        return _pcm[key]
    if key in _making:
        return await asyncio.shield(_making[key])
    fut = _making[key] = asyncio.get_running_loop().create_future()
    try:
        audio = await (_own_voice_audio(text, lang, key[0]) if keep else _first_voice(text, lang, key[0]))
        pcm = _trim(await _decode(audio))
        if not isinstance(audio, OfflineVoice):
            if len(_pcm) > 600:
                _pcm.pop(next(iter(_pcm)))
            _pcm[key] = pcm
        if keep:
            os.makedirs(CACHE, exist_ok=True)
            with open(_cache_file(key), "wb") as fh:
                fh.write(pcm)
        fut.set_result(pcm)
        return pcm
    except Exception as e:
        fut.set_exception(e)
        fut.exception()                          # mark as read: nobody else may be waiting
        raise
    finally:
        _making.pop(key, None)


async def warm(langs=("hi", "en"), questions=True):
    """Fixed phrases and every card's questions, made once and kept on disk (about 15 MB)."""
    from . import callflow, cards, outbound
    todo = [(a, l) for l in langs for a in ACK[l] + tts.ACKS["en-IN" if l == "en" else "hi-IN"]]
    todo += [(p, l) for v in i18n.PHRASES.values() for l, t in v.items() if l in langs and "{" not in t for p in tts.sentences(t)]
    todo += [(d["ask_hi"], "hi") for c in (cards.scope() or cards.load()).values() for d in cards.details(c) if d.get("ask_hi") and "hi" in langs and questions]
    todo += [(i18n.t("anything_else", l, hon=h), l) for l in langs for h in ("sir", "ma'am", "ji" if l == "en" else "जी")]
    todo += [(p, "hi") for c in cards.scope().values() for x in [*(c.get("end_say") or []), *[y for d in c["details"] for y in d.get("then") or []]]
             for p in tts.sentences(x["hi"])]
    if cards.scope() and "hi" in langs:                  # the lines with a name in them, for the CSP of the demo
        from . import one_real
        codes = ["TST01004"] + ([one_real.cleared()["csp_code"]] if one_real.cleared() else [])
        for csp in db.q("SELECT c.*, r.name AS rm FROM csps c JOIN rms r ON r.id=c.rm_id WHERE c.csp_code IN (?,?)", (codes[0], codes[-1])):
            who = {"rm": csp["rm"].split()[0], "name": csp["name"].split()[0]}
            lines = [callflow.greeting({"direction": "outbound"}, csp, "hi")] + [i18n.t(k, "hi", **who) for k in ("how_help", "thanks_name", "outside", "close_short", "close_ticket", "rm_note")]
            lines += [i18n.t(k, "hi", topic=x, **who) for k in ("side_topic", "side_again") for x in ("पैसे", "commission")]
            lines += [outbound.opening(p, csp, "hi") for p in ("slab_target", "slab_simple", "pending_documents")]
            todo += [(p, "hi") for x in lines for p in tts.sentences(callflow.polite(x))]
    todo = [(callflow.polite(t), l) for t, l in todo] + ([("अच्छा।", "hi"), ("ठीक है।", "hi")] if cards.scope() else [])
    todo = [x for x in dict.fromkeys(todo) if not os.path.exists(_cache_file((voice_name(x[1]), x[0])))]
    gate = asyncio.Semaphore(2)      # more at once and Edge starts to stall

    async def one(t, l):
        async with gate:
            try:
                await voice_of(t, l, keep=True)
            except Exception as e:
                log.warning("Could not warm %r: %s", t[:40], e)
    await asyncio.gather(*[one(*x) for x in todo])
    return len(todo)


# ---------------------------------------------------------------- the call
class VoiceCall:
    """line: an object with async send(pcm), async clear(), async event(dict). hear/voice/vad can be replaced in tests."""

    def __init__(self, line, call_id: int, lang: str = "hi", vad=None, hear_fn=None, voice_fn=None):
        self.line, self.call_id, self.lang = line, call_id, lang
        self.vad, self.hear, self.voice = vad or make_vad(), hear_fn or hear, voice_fn or voice_of
        self.listen_in = hear_fn or (lambda pcm, lang: hear(pcm, lang, backup=False))
        self.buf, self.clock = b"", 0.0
        self.pre = collections.deque(maxlen=10)          # 0.3 s kept from before speech was noticed
        self.in_speech, self.seg, self.voiced, self.quiet = False, bytearray(), 0.0, 0.0
        self.last_voice = 0.0
        self.levels = collections.deque(maxlen=20)       # how loud this caller is, to ignore voices in the background
        self.pieces: list[dict] = []                     # the caller's turn so far: {"task", "text", "voiced"}
        self.prep = None                                 # {"text", "task"}: the answer being prepared
        self.committing = None                           # the turn is final and being answered
        self.acked_at = -99.0
        self.out: collections.deque = collections.deque()   # sentences to play: {"text", "task"/"pcm", "pos"}
        self.duck = 1.0
        self.held = False                                # quiet because the caller speaks; may go on if it was "हाँ जी"
        self.idle_since, self.nudges, self.wait_s = None, 0, SILENCE_S
        self.over_agent = 0.0                            # agent audio left when the caller started speaking over it
        self.unclear = 0
        self.ending = self.ended = False
        self.caller_audio, self.agent_audio = bytearray(), bytearray()
        self.timing = None
        self.turns: list[dict] = []
        self.monologue_at = None
        self.early = None                                # transcription started before the pause was long enough
        self.peeks: list = []                            # transcriptions of speech still going on, only to spot a secret
        self.seg_no = 0
        self.hush = 0.0                                  # > 0: a secret is being said; not recorded, not transcribed
        self.muted_s = 0.0
        self.echo_seen = 0
        self.n_blocks = 0
        from . import cards
        self.calm = bool(cards.scope())                  # demo: no filler "अच्छा", no stopping for a word or two
        self.echo = False                                # the agent has heard itself: loudspeaker and mic in one room
        self.spoken: collections.deque = collections.deque(maxlen=8)    # (when, sentence) the agent said last

    # ---- the agent's voice
    def speaking(self) -> bool:
        return bool(self.out)

    def _left_s(self) -> float:
        return sum((len(s["pcm"]) - s["pos"]) / (RATE * 2) if s.get("pcm") else 1.5 for s in self.out)

    def _keeps(self) -> bool:
        """The greeting and the reason for the call are always said to the end (28 Dec: "Hello" cut every one of them)."""
        return bool(self.out and self.out[0].get("keep"))

    def _just_listening(self, text: str) -> bool:
        from . import cards
        return tt.is_backchannel(text) or bool(cards.scope()) and tt.is_presence(text)

    def say(self, text: str, kind: str = "reply", keep: bool = False):
        if kind not in ("ack", "filler"):
            self.last_text = text
        for part in tts.sentences(text):
            self.out.append({"text": part, "task": asyncio.ensure_future(self.voice(part, self.lang)), "pcm": None, "pos": 0,
                             "kind": kind, "keep": keep})
        self.idle_since = None

    def _next_block(self) -> bytes:
        need, got = BLOCK * 2, b""
        if self.held:
            return b"\0" * need
        while self.out and len(got) < need:
            s = self.out[0]
            if s["pcm"] is None:
                if not s["task"].done():
                    break
                if s["task"].exception():
                    log.error("No voice for %r: %s", s["text"][:60], s["task"].exception())
                    self._emit({"type": "error", "message": "The voice service failed: read the reply from the screen"})
                    self.out.popleft()
                    continue
                s["pcm"] = s["task"].result()
                self._first_sound(s["kind"])
            if s["pos"] == 0:
                self.spoken.append([self.clock, s["text"]])
            chunk = s["pcm"][s["pos"]:s["pos"] + need - len(got)]
            s["pos"] += len(chunk)
            got += chunk
            if s["pos"] >= len(s["pcm"]):
                s["done"] = True
                self.said_done = (getattr(self, "said_done", "") + " " + s["text"]).strip()
                self.out.popleft()
        if self.duck < 1 and got:
            got = (np.frombuffer(got, dtype="<i2") * self.duck).astype("<i2").tobytes()
        return got + b"\0" * (need - len(got))

    async def interrupt(self):
        """The caller has taken the turn: silence at once; the log keeps only what was really heard."""
        if not self.out or self.ending:
            return
        cur = self.out[0]
        part = ""
        if cur.get("pcm"):
            w = cur["text"].split()
            part = " ".join(w[:int(len(w) * cur["pos"] / len(cur["pcm"]))])
        was_reply = any(s["kind"] == "reply" for s in self.out)
        heard = f"{getattr(self, 'said_done', '')} {part}".strip()
        for s in self.out:
            s["task"].cancel()
        self.out.clear()
        self.duck, self.held = 1.0, False
        await self.line.clear()
        if was_reply:
            await asyncio.to_thread(agent.note_interrupted, self.call_id, heard)
        self._emit({"type": "interrupted", "heard": heard})

    async def typed(self, text: str):
        """A line typed on the console: same as spoken, answered at once."""
        await self.interrupt()
        fut = asyncio.get_running_loop().create_future()
        fut.set_result((text, "typed", 0))
        self.pieces.append({"task": fut, "text": None, "voiced": 1000.0, "over": 0.0, "end": self.clock})
        self.last_voice = self.clock - tt.HESITATING_MS / 1000

    # ---- the caller
    async def feed(self, pcm: bytes):
        self.buf += pcm
        while len(self.buf) >= BLOCK * 2 and not self.ended:
            block, self.buf = self.buf[:BLOCK * 2], self.buf[BLOCK * 2:]
            await self._block(block)

    async def _block(self, block: bytes):
        self.clock += BLOCK_MS / 1000
        x = np.frombuffer(block, dtype="<i2").astype(np.float32) / 32768
        rms = float(np.sqrt(np.mean(x ** 2)))
        loud = self.vad(x)
        if loud and len(self.levels) >= 8 and rms < 0.12 * float(np.median(self.levels)) and not self.in_speech:
            loud = False                                 # far quieter than the caller: someone in the shop, a TV
        self.caller_audio += block
        self.peak = max(getattr(self, "peak", 0.0), rms)
        self.n_blocks += 1
        if loud and self._is_echo(x):
            loud = False
        if self.n_blocks % 8 == 0:                       # 4 times a second: what the agent hears, for the page's meter
            self._emit({"type": "level", "level": round(self.peak, 4), "speech": bool(loud), "agent": self.speaking()})
            self.peak = 0.0
        if self.hush > 0:                                # the caller is still saying the secret
            self._mute(len(self.caller_audio) - len(block))
            self.hush = HUSH_MS if loud else self.hush - BLOCK_MS
            self.idle_since = None
            self.pre.clear()
        elif loud:
            await self._loud(block, rms)
        else:
            self._soft(block)
        await self._advance()
        out = self._next_block()
        self.agent_audio += out
        await self.line.send(out)
        if not self.out and self.idle_since is None and not self.in_speech:
            self.idle_since = self.clock
        if self.ending and not self.out:
            self.ended = True
            self._emit({"type": "ended"})

    async def _loud(self, block, rms):
        if not self.in_speech:
            self.in_speech, self.voiced, self.quiet = True, 0.0, 0.0
            self.seg = bytearray(b"".join(self.pre))
            self.seg_no += 1
            self.over_agent = 2.0 if self._answering() else self._left_s() if self.speaking() else 0.0
        self.seg += block
        self.voiced += BLOCK_MS
        self.quiet, self.last_voice = 0.0, self.clock
        self.early = None
        self.idle_since = None
        n = sum(self.voiced >= x for x in PEEK_MS)
        if PEEK and n and self.voiced - BLOCK_MS < PEEK_MS[n - 1]:
            self.peeks.append((self.seg_no, asyncio.ensure_future(self.listen_in(bytes(self.seg), self.lang))))
        if rms > 0.004 and not self.speaking():          # over the agent it may be an echo: says nothing about the caller
            self.levels.append(rms)
        if self.speaking() and not self.ending:
            if self._keeps():
                pass
            elif self.calm:                              # keep talking, a little softer; only a real sentence stops the agent
                if self.voiced >= CALM_SURE_MS:
                    await self.interrupt()
                elif self.voiced >= 300:
                    self.duck = 0.6
            elif self.echo:
                pass                                     # may be the agent's own voice: only words stop it (_check_peeks)
            elif self.voiced >= tt.SURE_MS:
                await self.interrupt()
            elif self.voiced >= tt.BARGE_MS:
                if not self.held:                        # silence now; the words decide if the agent goes on or gives up
                    self.held = True
                    await self.line.clear()
            elif self.voiced >= 190:
                self.duck = 0.4                          # give way at once, stop when it is a real interruption
        if len(self.seg) > RATE * 2 * 24:                # speech-to-text takes at most 30 s: cut long speech in pieces
            self._close_piece()
            self.in_speech = True

    def _answering(self) -> bool:
        """The caller's turn is over and its answer is on the way: a "हाँ जी" now is not a new turn."""
        return bool(self.committing or any(s["kind"] in ("ack", "filler") for s in self.out)
                    or self.timing and "answer_ms" not in self.timing and self.prep
                    and self.clock - self.timing["stop"] < 8)

    def _yes_counts_from(self) -> float:
        """A "हाँ" in the last second of a yes/no question is its answer; over any other line it never is."""
        return 1.0 if tt.yes_no_question(getattr(self, "last_text", "")) else 0.0

    def _go_on(self):
        self.duck = 1.0
        if self.held:
            self.held = False
            if self.out and self.out[0].get("pcm"):      # pick up a moment before the stop
                self.out[0]["pos"] = max(0, self.out[0]["pos"] - RATE * 2 * 3 // 10)

    def _soft(self, block):
        self.pre.append(block)
        if not self.in_speech:
            return
        self.seg += block
        self.quiet += BLOCK_MS
        if self.quiet >= SEGMENT_PAUSE_MS:
            self._close_piece()
        elif self.early is None and self.quiet >= EARLY_MS and self.voiced >= 150:
            self.early = asyncio.ensure_future(self._hear(bytes(self.seg)))

    def _close_piece(self):
        end = len(self.caller_audio)
        self.pieces.append({"task": self.early or asyncio.ensure_future(self._hear(bytes(self.seg))), "text": None,
                            "voiced": self.voiced, "over": self.over_agent, "end": self.last_voice,
                            "audio": (end - len(self.seg), end)})
        self.early = None
        self.in_speech, self.seg, self.voiced, self.over_agent = False, bytearray(), 0.0, 0.0

    async def _hear(self, pcm):
        t = time.time()
        text, engine = await self.hear(pcm, self.lang)
        return text, engine, round((time.time() - t) * 1000)

    # ---- secrets and the recording
    def _mute(self, a: int, b: int | None = None):
        """This part of the caller's audio becomes silence, in memory, long before anything is written to disk."""
        b = len(self.caller_audio) if b is None else min(b, len(self.caller_audio))
        a = max(0, a - a % 2)
        if b > a:
            self.caller_audio[a:b] = bytes(b - a)
            self.muted_s += (b - a) / (RATE * 2)

    def _open_audio_from(self) -> int:
        """Where the caller's unfinished turn starts in the recording."""
        starts = [p["audio"][0] for p in self.pieces if p.get("audio")]
        if self.in_speech:
            starts.append(len(self.caller_audio) - len(self.seg))
        return min(starts, default=len(self.caller_audio))

    async def _stop_secret(self, text: str):
        """Cut in politely, forget what was said, and record nothing until the caller has gone quiet."""
        self._mute(self._open_audio_from())
        self.hush = HUSH_MS if self.in_speech else 1.0
        self.in_speech, self.seg, self.voiced, self.over_agent = False, bytearray(), 0.0, 0.0
        self.early, self.peeks, self.pieces = None, [], []
        self._drop_prep()
        self.unclear = self.nudges = 0
        self.timing = None
        if self.committing:                              # an earlier line is being answered: that answer comes first
            await asyncio.gather(self.committing, return_exceptions=True)
        await self.interrupt()
        self._emit({"type": "caller", "text": callflow.clean(self.call_id, text)[0]})
        self._emit({"type": "secret_stopped"})
        self.committing = asyncio.ensure_future(asyncio.to_thread(agent.handle_turn, self.call_id, text))

    async def _check_peeks(self):
        for peek in list(self.peeks):
            seg, t = peek
            if not t.done():
                continue
            self.peeks.remove(peek)
            if t.cancelled() or t.exception() or seg != self.seg_no or not self.in_speech:
                continue                                 # finished speech is judged by its full transcription
            said = " ".join([p["text"] for p in self.pieces if p["text"]] + [t.result()[0]]).strip()
            if callflow.sharing(self.call_id, said):
                await self._stop_secret(said)
                return
            now = t.result()[0]
            if self.echo and self.speaking() and len(tt.words(now)) >= 3 and not self._own_voice(now) and not tt.is_backchannel(now):
                await self.interrupt()

    def _is_echo(self, x: np.ndarray) -> bool:
        """The microphone picks up the agent's own voice from a loudspeaker (phone or laptop on the table): the last
        0.4 s of sound match what was played up to 0.6 s ago, and nothing as loud as the caller is left over."""
        n, back = int(0.4 * RATE), int(0.6 * RATE)
        ref = np.frombuffer(bytes(self.agent_audio[-(n + back) * 2:]), dtype="<i2").astype(np.float32) / 32768
        mic = np.frombuffer(bytes(self.caller_audio[-n * 2:]), dtype="<i2").astype(np.float32) / 32768
        if len(ref) < n + BLOCK or len(mic) < n or float(np.abs(ref).max()) < 0.01:
            return False
        size = 1 << int(np.ceil(np.log2(len(ref) + n)))
        match = np.fft.irfft(np.fft.rfft(ref, size) * np.conj(np.fft.rfft(mic, size)), size)[:len(ref) - n + 1]
        power = np.concatenate(([0.0], np.cumsum(ref.astype(np.float64) ** 2)))
        played = np.sqrt(np.maximum(power[n:] - power[:-n], 1e-6))[:len(match)]
        rho = float(np.max(np.abs(match) / played) / (float(np.linalg.norm(mic)) + 1e-9))
        if rho < 0.3:
            return False
        left = float(np.sqrt(np.mean(x ** 2))) * float(np.sqrt(max(0.0, 1 - rho ** 2)))
        if len(self.levels) >= 8 and left > 0.5 * float(np.median(self.levels)):
            return False                                 # somebody is talking over it
        self.echo_seen += 1
        if not self.echo and self.echo_seen >= 4:        # one look-alike moment between two voices is chance
            self.echo = True
            self._emit({"type": "own_voice", "text": "(loudspeaker echo)"})
        return True

    def _own_voice(self, text: str, over: bool = False) -> bool:
        """What was heard is the agent's own last words, out of the loudspeaker and back in through the microphone."""
        w = tt.words(text)
        said = {x for at, s in self.spoken if self.clock - at < 12 for x in tt.words(s)}
        if len(w) < 3:                                   # "नमस्ते जी" while it is saying just that
            return self.echo and over and bool(w) and all(x in said for x in w)
        if self.echo:                                    # already known to come back: a misheard copy counts too
            said = {x.replace("ँ", "ं") for x in said}
            same = lambda x: x in said or len(x) > 3 and bool(difflib.get_close_matches(x, said, 1, 0.66))  # noqa: E731
            return sum(same(x.replace("ँ", "ं")) for x in w) >= 0.6 * len(w)
        return sum(x in said for x in w) >= 0.75 * len(w)

    def _drop_prep(self):
        if self.prep:
            self.prep["task"].cancel()
            self.prep = None

    # ---- deciding, on every block
    async def _advance(self):
        if self.peeks:
            await self._check_peeks()
        for p in list(self.pieces):
            if p in self.pieces and p["text"] is None and p["task"].done():
                await self._piece_ready(p)
        if self.committing:
            if self.committing.done():
                t, self.committing = self.committing, None
                if t.exception():
                    log.error("Turn failed on call %s: %s", self.call_id, t.exception())
                    self._emit({"type": "error", "message": f"This turn failed: {t.exception()}"})
                    self.say(i18n.t("not_understood_retry", self.lang))
                else:
                    self._reply(t.result())
            return
        if self.in_speech or any(p["text"] is None for p in self.pieces):
            return
        text = " ".join(p["text"] for p in self.pieces if p["text"]).strip()
        if not text:
            self.pieces = []
            self._check_silence()
            return
        if not self.prep or self.prep["text"] != text:
            self._drop_prep()
            self.prep = {"text": text, "task": asyncio.ensure_future(asyncio.to_thread(
                agent.prepare_turn, self.call_id, text, self._early_reply(asyncio.get_running_loop())))}
        if self._keeps():
            return
        quiet_ms = (self.clock - self.last_voice) * 1000
        wait = tt.end_wait_ms(text)
        if quiet_ms < wait:
            return
        if self.timing is None or self.timing["stop"] != self.last_voice:
            self.timing = {"stop": self.last_voice, "text": text, "wait_ms": wait, "decided_ms": round(quiet_ms),
                           "stt_ms": self.pieces[-1].get("stt_ms"), "stt": self.pieces[-1].get("engine")}
        ready = self.prep["task"].done()
        if not self.calm and not self.speaking() and self.clock - self.acked_at > 3 and not tt.asks_to_hold(text) and not ready:
            self.acked_at = self.clock
            self.say(ACK["en" if self.lang == "en" else "hi"][len(self.turns) % 2], kind="ack")
        elif not ready and quiet_ms > (2.5 if self.calm else FILLER_AFTER_S) * 1000 and not self.speaking() and not self.timing.get("filler"):
            self.timing["filler"] = True
            self.say("One moment, please." if self.lang == "en" else "एक सेकंड जी, मैं देख रही हूँ।", kind="filler")
        if ready:
            self.timing["brain_ms"] = round((self.clock - self.last_voice) * 1000)
            self.pieces, self.prep, self.nudges, self.unclear = [], None, 0, 0
            self.wait_s = HOLD_S if tt.asks_to_hold(text) else SILENCE_S
            self._emit({"type": "caller", "text": callflow.clean(self.call_id, text)[0]})
            self.committing = asyncio.ensure_future(asyncio.to_thread(agent.handle_turn, self.call_id, text))

    async def _piece_ready(self, p):
        try:
            p["text"], p["engine"], p["stt_ms"] = p["task"].result()
        except Exception as e:
            p["text"] = ""
            self._emit({"type": "error", "message": str(e)[:200]})
            if p.get("audio"):
                self._mute(*p["audio"])                  # nobody knows what was said here: it is not kept
        text = p["text"]
        if text and p not in self.pieces:
            return
        if self.ending:                                  # "धन्यवाद" over the goodbye: the goodbye is still said in full
            self.pieces.remove(p)
            return
        if text and (p["over"] > 0 or self.echo) and self._own_voice(text, p["over"] > self._yes_counts_from()):
            self.echo = True
            self.pieces.remove(p)
            self._go_on()
            self._emit({"type": "own_voice", "text": text})
            return
        joined = " ".join(x["text"] for x in self.pieces if x["text"]).strip()
        if text and p["engine"] != "typed" and callflow.sharing(self.call_id, joined):
            await self._stop_secret(joined)
            return
        if not re.search(r"[A-Za-z0-9\u0900-\u097F]", text):
            text = p["text"] = ""
        if self._keeps() and p["over"] > 0:              # said to the end; a real answer is kept for afterwards
            near = p["over"] <= 1.5
            if not text or not near and len(tt.words(text)) < 4 or tt.is_presence(text) or tt.is_backchannel(text) and p["over"] > self._yes_counts_from():
                self.pieces.remove(p)
                if text:
                    self._emit({"type": "listening", "text": text})
            self._go_on()
            return
        if self.speaking() and p["over"] > 0:
            if not text or (self._just_listening(text) and p["over"] > self._yes_counts_from()):
                self.pieces.remove(p)                    # "हाँ", "हम्म", a cough: go on speaking
                self._go_on()
                if text:
                    self._emit({"type": "listening", "text": text})
                return
            await self.interrupt()
        elif text and p["over"] > self._yes_counts_from() and self._just_listening(text):
            self.pieces.remove(p)                        # said while the answer was on its way, or as it ended
            self._go_on()
            self._emit({"type": "listening", "text": text})
            return
        self._go_on()
        if not text and p["voiced"] >= 800 and len(self.pieces) == 1:
            self.unclear += 1                            # clearly speech, no words: ask again; third time: RM calls back
            self.pieces.remove(p)
            if self.unclear >= 3:
                self.committing = asyncio.ensure_future(asyncio.to_thread(agent.give_up, self.call_id, "unclear"))
            elif not self.speaking():
                self.say(i18n.t("not_understood_retry", self.lang), kind="unclear")
                self._emit({"type": "unclear", "n": self.unclear})

    def _early_reply(self, loop):
        """The brain's reply text is complete before the rest of its answer: start making its audio."""
        def on_reply(text):
            for part in tts.sentences(_LEADING_ACK.sub("", text)):
                if "{{" not in part:
                    loop.call_soon_threadsafe(lambda p=part: asyncio.ensure_future(self._quiet_make(p)))
        return on_reply

    async def _quiet_make(self, text):
        try:
            await self.voice(text, self.lang)
        except Exception:
            pass

    def _reply(self, res: dict):
        self.lang = (res.get("call") or {}).get("lang") or self.lang
        text = res.get("reply") or ""
        self._emit({"type": "reply", "res": res})
        if self.clock - self.acked_at < 6 and len(tts.sentences(text)) > 1:
            text = _LEADING_ACK.sub("", text)            # "जी।" was already said
        self.said_done = ""
        if self.timing:
            self.timing["by"] = (res.get("turn") or {}).get("engine") or "app"      # card / app: no brain needed
            self.timing["turn_ms"] = round((self.clock - self.timing["stop"]) * 1000)
        if text:
            self.say(text, keep=self.calm and bool(res.get("opening")))
        if res.get("ended"):
            self.ending = True

    def _first_sound(self, kind):
        t = self.timing
        if not t:
            return
        ms = round((self.clock - t["stop"]) * 1000)
        if kind in ("ack", "filler", "reply") and "first_sound_ms" not in t:
            t["first_sound_ms"] = ms
        if kind == "reply" and "answer_ms" not in t:
            t["answer_ms"] = ms
            row = {"call_id": self.call_id, "ts": time.time(), **{k: v for k, v in t.items() if k not in ("stop", "text")}}
            self.turns.append(row)
            self._emit({"type": "timing", **row})
            try:
                os.makedirs(os.path.dirname(METRICS), exist_ok=True)
                with open(METRICS, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
            except OSError:
                pass

    def _check_silence(self):
        if self.idle_since is None or self.speaking() or self.ending or self.clock - self.idle_since < self.wait_s:
            return
        self.nudges += 1
        self.wait_s = SILENCE_S
        self._emit({"type": "silence", "n": self.nudges})
        if self.nudges > TRIES:
            self.committing = asyncio.ensure_future(asyncio.to_thread(agent.give_up, self.call_id, "silence"))
        else:
            self.say(i18n.t("can_you_hear" if self.nudges == 1 else "can_you_hear_2", self.lang), kind="nudge")

    def _emit(self, ev):
        asyncio.ensure_future(self.line.event(ev))

    # ---- start and end
    def start(self, greeting: str):
        self.said_done = ""
        self.say(greeting, kind="greeting", keep=self.calm)
        if self.hear is hear:
            asyncio.ensure_future(asyncio.to_thread(open_line))
        asyncio.ensure_future(self._prepare_phrases())

    async def _prepare_phrases(self):
        """The fixed lines with this caller's and RM's names, made while the greeting plays."""
        c = await asyncio.to_thread(agent._call, self.call_id)
        csp, rm = agent._people(c)
        kw = {"name": csp["name"].split()[0] if csp else "", "rm": agent._rm_first(c), "no": "\x00"}
        lang = "en" if self.lang == "en" else "hi"
        for key in ("how_help", "raised", "rm_noted", "rm_note", "close_ticket", "close_noted", "angry_noted"):
            for part in tts.sentences(i18n.t(key, lang, **kw)):
                if "\x00" not in part:
                    await self._quiet_make(part)

    async def close(self):
        """The line is gone (hung up, dropped, or the agent said goodbye): log the call and keep the recording."""
        self.ended = True
        if self.in_speech or any(p["text"] is None for p in self.pieces):
            self._mute(self._open_audio_from())          # cut off before it was understood: could be a secret
        self._drop_prep()
        if self.committing:
            await asyncio.gather(self.committing, return_exceptions=True)
        for s in self.out:
            s["task"].cancel()
        await asyncio.to_thread(self._wrap_up)

    def _wrap_up(self):
        agent.hangup(self.call_id)
        try:
            from .telephony import CallRecorder
            r = CallRecorder(RATE)
            r.caller, r.agent = self.caller_audio, [(0.0, bytes(self.agent_audio))]
            r.save(self.call_id)
        except Exception:
            log.exception("Saving the recording failed for call %s", self.call_id)


if __name__ == "__main__":
    print(asyncio.run(warm()), "phrases made")
