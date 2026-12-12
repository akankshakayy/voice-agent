"""Server-side text-to-speech using Microsoft Edge's free neural voices (edge-tts).

No API key needed, but the server needs internet access. Browsers on Linux often have
no Hindi voice, so the call console plays this audio and only falls back to the
browser's own speech engine if this fails.

Speed (the console's caller-stops -> agent-speaks time):
- the console asks for one sentence at a time and plays the first as soon as it is ready
- prefetch(): the agent starts synthesising a reply's first sentence (and the greeting) while its HTTP answer is still
  on the way, so the console's request finds the audio ready or in flight
- warm_common(): fixed phrases (greetings' tails, "please repeat", goodbye...) are synthesised at start-up
"""
import asyncio
import os
import re
import threading

import edge_tts

VOICES = {
    "hi-IN": os.environ.get("TTS_VOICE_HI", "hi-IN-SwaraNeural"),
    "en-IN": os.environ.get("TTS_VOICE_EN", "en-IN-NeerjaNeural"),
}

_cache: dict[tuple[str, str], bytes] = {}
_inflight: dict[tuple[str, str], threading.Event] = {}
_lock = threading.Lock()
_CACHE_MAX = 400


def sentences(text: str) -> list[str]:
    """Split at sentence ends (। . ? !) so the first one can be spoken while the rest is synthesised."""
    parts = [p.strip() for p in re.split(r"(?<=[।?!.])\s+", (text or "").strip()) if p.strip()]
    # Only tiny pieces ("जी।") ride along with the next one; a short acknowledgement ("समझ गई जी।") stays its own
    # sentence, because it is already synthesised (ACKS) and plays at once while the next one is made
    out = []
    for p in parts:
        if out and len(out[-1]) < 6:
            out[-1] = f"{out[-1]} {p}"
        else:
            out.append(p)
    return out


async def _make(text: str, voice: str) -> bytes:
    audio = bytearray()
    async for chunk in edge_tts.Communicate(text, voice).stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
    if not audio:
        raise RuntimeError("TTS returned no audio")
    return bytes(audio)


def _store(key, audio: bytes):
    with _lock:
        if len(_cache) >= _CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        _cache[key] = audio


async def synthesize(text: str, lang: str = "hi-IN") -> bytes:
    voice = VOICES.get(lang, VOICES["hi-IN"])
    key = (voice, text)
    if key in _cache:
        return _cache[key]
    ev = _inflight.get(key)
    if ev is not None:                       # a prefetch is making it right now: wait for that instead
        await asyncio.get_running_loop().run_in_executor(None, ev.wait, 15)
        if key in _cache:
            return _cache[key]
    audio = await _make(text, voice)
    _store(key, audio)
    return audio


def prefetch(text: str, lang: str = "hi-IN", first_only: bool = True):
    """Start synthesising in the background (from sync code: the agent's turn handler)."""
    if os.environ.get("TTS_PREFETCH", "1") == "0" or not text:
        return
    pieces = sentences(text)
    pieces = pieces[:1] if first_only else pieces
    voice = VOICES.get(lang, VOICES["hi-IN"])
    for piece in pieces:
        key = (voice, piece)
        with _lock:
            if key in _cache or key in _inflight:
                continue
            ev = _inflight[key] = threading.Event()

        def run(piece=piece, key=key, ev=ev):
            try:
                _store(key, asyncio.run(_make(piece, voice)))
            except Exception:
                pass
            finally:
                ev.set()
                with _lock:
                    _inflight.pop(key, None)
        threading.Thread(target=run, daemon=True, name="tts-prefetch").start()


# The agent opens every reply with one of these (llm_engine._language_rules), so its first words are ready
ACKS = {"hi-IN": ["समझ गई जी।", "ठीक है जी।", "अच्छा जी।", "जी, बिल्कुल।", "धन्यवाद जी।", "माफ़ कीजिए जी।"],
        "en-IN": ["I see.", "Okay.", "Sure.", "Thank you.", "Sorry about that."]}


def warm_common():
    """Synthesise the fixed phrases once at start-up (both languages), one at a time in one background thread, so
    the warm-up never holds up a live call's own prefetches."""
    if os.environ.get("TTS_PREFETCH", "1") == "0" or os.environ.get("TTS_WARM", "1") == "0":
        return
    from . import i18n
    todo = [(a, lang) for lang, acks in ACKS.items() for a in acks]
    todo += [(piece, "en-IN" if lang == "en" else "hi-IN")
            for variants in i18n.PHRASES.values() for lang, text in variants.items() if "{" not in text
            for piece in sentences(text)]

    def run():
        for piece, lang in todo:
            key = (VOICES[lang], piece)
            if key in _cache or key in _inflight:
                continue
            try:
                _store(key, asyncio.run(_make(piece, VOICES[lang])))
            except Exception:
                pass
    threading.Thread(target=run, daemon=True, name="tts-warm").start()
