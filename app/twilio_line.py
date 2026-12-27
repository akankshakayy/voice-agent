"""One phone call through Twilio, on the same voice engine as the console (app/voice.py). Steps: docs/DEMO_TOMORROW.md.

Twilio rings the number, then opens a websocket to us (<Connect><Stream>): JSON messages, audio as base64 8 kHz mu-law.
A Twilio trial account strips <Stream>, so the account must be upgraded first. Knowlarity's code is separate and unchanged.

    TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_NUMBER=+1...
    TWILIO_STREAM_KEY=<long random>        # secret part of our websocket address; also signs each call we place
    TELEPHONY_PUBLIC_WSS=wss://<tunnel>    # this laptop, as seen from outside
    TELEPHONY_ALLOWED_CALLERS=98xxxxxxxx   # the only numbers that can be dialled; empty = nobody
    TWILIO_OUTBOUND=1                      # off by default

    .venv/bin/python -m app.twilio_line check                                  # what is still missing; calls nobody
    .venv/bin/python -m app.twilio_line call --to 98xxxxxxxx --csp TST01004    # places the call
"""
import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from xml.sax.saxutils import quoteattr

import numpy as np

from . import agent, db, telephony, voice

log = logging.getLogger("eko.twilio")
PHONE_RATE = 8000
VALID_S = 300                     # a placed call must connect within this time
MAX_CALL_S = 600
_used: dict[str, float] = {}      # signatures already answered: each placed call opens one stream


class Refused(Exception):
    """A call that must not be placed."""


# ---------------------------------------------------------------- sound: 8 kHz mu-law <-> 16 kHz PCM
def _table() -> np.ndarray:
    u = ~np.arange(256, dtype=np.uint8)
    v = (((u & 0x0F).astype(np.int32) << 3) + 0x84 << ((u >> 4) & 7)) - 0x84
    return np.where(u & 0x80, -v, v).astype(np.int16)


_DECODE = _table()


def ulaw_to_pcm(b: bytes) -> np.ndarray:
    return _DECODE[np.frombuffer(b, dtype=np.uint8)]


def pcm_to_ulaw(x: np.ndarray) -> bytes:
    x = x.astype(np.int32)
    sign = np.where(x < 0, 0x80, 0)
    m = np.minimum(np.abs(x), 32635) + 0x84
    exp = np.floor(np.log2(m)).astype(np.int32) - 7
    return (~(sign | (exp << 4) | ((m >> (exp + 3)) & 0x0F)) & 0xFF).astype(np.uint8).tobytes()


_n = np.arange(31) - 15
_FIR = np.sinc(_n * 0.46) * 0.46 * np.hamming(31)
_FIR /= _FIR.sum()


class Up:
    """8 kHz -> 16 kHz, continuous across packets."""

    def __init__(self):
        self.tail = np.zeros(30)

    def __call__(self, x: np.ndarray) -> bytes:
        y = np.zeros(len(x) * 2)
        y[::2] = x
        z = np.concatenate([self.tail, y])
        self.tail = z[-30:]
        return np.clip(np.convolve(z, _FIR * 2, "valid"), -32768, 32767).astype("<i2").tobytes()


class Down:
    """16 kHz -> 8 kHz, continuous across packets (packets hold an even number of samples)."""

    def __init__(self):
        self.tail = np.zeros(30)

    def __call__(self, pcm: bytes) -> np.ndarray:
        z = np.concatenate([self.tail, np.frombuffer(pcm, dtype="<i2")])
        self.tail = z[-30:]
        return np.clip(np.convolve(z, _FIR, "valid")[::2], -32768, 32767).astype(np.int16)


# ---------------------------------------------------------------- who may be called
def _key() -> str:
    return os.environ.get("TWILIO_STREAM_KEY", "")


def key_ok(key: str) -> bool:
    return len(_key()) >= 16 and hmac.compare_digest(key.encode(), _key().encode())


def _sign(fields: dict) -> str:
    text = "|".join(str(fields[k]) for k in ("csp", "to", "purpose", "brain", "exp", "nonce"))
    return hmac.new(_key().encode(), text.encode(), hashlib.sha256).hexdigest()


def ticket_for(csp: str, to: str, purpose: str, brain: str) -> dict:
    f = {"csp": csp, "to": to, "purpose": purpose, "brain": brain, "exp": str(int(time.time()) + VALID_S), "nonce": secrets.token_hex(6)}
    return {**f, "sig": _sign(f)}


def ticket_ok(f: dict) -> bool:
    """The stream belongs to a call we placed, recently, once, to an allowed number."""
    try:
        good = hmac.compare_digest(_sign(f), str(f.get("sig"))) and int(f["exp"]) > time.time()
    except (KeyError, ValueError):
        return False
    for s in [s for s, t in _used.items() if t < time.time() - VALID_S]:
        _used.pop(s)
    if not good or f["sig"] in _used or not telephony.caller_allowed(f["to"]):
        return False
    _used[f["sig"]] = time.time()
    return True


def missing() -> list[str]:
    need = [k for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_NUMBER", "TWILIO_STREAM_KEY", "TELEPHONY_PUBLIC_WSS",
                        "TELEPHONY_ALLOWED_CALLERS") if not os.environ.get(k)]
    if _key() and len(_key()) < 16:
        need.append("TWILIO_STREAM_KEY (at least 16 characters)")
    if os.environ.get("TWILIO_OUTBOUND") != "1":
        need.append("TWILIO_OUTBOUND=1")
    return need


def place(to: str, csp_code: str, purpose: str = "support", brain: str = "claude-code", post=None) -> dict:
    """Ring an allowed number; the agent speaks first, as if calling test CSP csp_code."""
    if missing():
        raise Refused("Not set up yet: " + ", ".join(missing()))
    digits = re.sub(r"\D", "", to)[-10:]
    if len(digits) != 10 or not telephony.caller_allowed(digits):
        raise Refused("That number is not in TELEPHONY_ALLOWED_CALLERS")
    csp = db.q("SELECT * FROM csps WHERE csp_code=?", (csp_code,), one=True)
    if not csp or csp.get("source") != "synthetic":
        raise Refused("Only test CSPs (TST...) can be used")
    f = ticket_for(csp_code, digits, purpose, brain)
    url = f"{os.environ['TELEPHONY_PUBLIC_WSS'].rstrip('/')}/telephony/twilio/{_key()}"
    params = "".join(f"<Parameter name={quoteattr(k)} value={quoteattr(v)}/>" for k, v in f.items())
    import httpx
    sid = os.environ["TWILIO_ACCOUNT_SID"]
    r = (post or httpx.post)(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json", timeout=20,
                             auth=(sid, os.environ["TWILIO_AUTH_TOKEN"]),
                             data={"To": "+91" + digits, "From": os.environ["TWILIO_NUMBER"], "TimeLimit": str(MAX_CALL_S),
                                   "Twiml": f"<Response><Connect><Stream url={quoteattr(url)}>{params}</Stream></Connect></Response>"})
    body = r.json()
    if r.status_code >= 300:
        raise Refused(f"Twilio said {r.status_code}: {body.get('message')} (code {body.get('code')})")
    return {"sid": body.get("sid"), "status": body.get("status")}


# ---------------------------------------------------------------- the call
class TwilioLine:
    def __init__(self, ws, stream: str):
        self.ws, self.stream, self.down, self.buf, self.gone = ws, stream, Down(), b"", False

    async def _tell(self, **m):
        if not self.gone:
            try:
                await self.ws.send_text(json.dumps({**m, "streamSid": self.stream}))
            except Exception:
                self.gone = True

    async def send(self, pcm: bytes):
        await self._tell(event="media", media={"payload": base64.b64encode(pcm_to_ulaw(self.down(pcm))).decode()})

    async def clear(self):
        await self._tell(event="clear")

    async def event(self, e):
        if e["type"] in ("error", "interrupted", "silence", "unclear"):
            log.info("Twilio call: %s", {k: v for k, v in e.items() if k != "res"})


async def serve(ws):
    """One stream, from Twilio's "start" message until either side hangs up."""
    call, up = None, Up()
    try:
        while call is None or not call.ended:
            m = json.loads(await asyncio.wait_for(ws.receive_text(), 15))
            kind = m.get("event")
            if kind == "start" and call is None:
                f = (m.get("start") or {}).get("customParameters") or {}
                if not ticket_ok(f):
                    log.warning("Refused a Twilio stream that is not a call we placed")
                    return
                csp = db.q("SELECT id, source FROM csps WHERE csp_code=?", (f["csp"],), one=True)
                if not csp or csp["source"] != "synthetic":
                    return
                r = await asyncio.to_thread(agent.start_call, "outbound", None, f["purpose"], None, "hi", csp["id"], f["brain"], "full")
                call = voice.VoiceCall(TwilioLine(ws, m.get("streamSid") or m["start"].get("streamSid")), r["call_id"], "hi")
                call.start(r["reply"])
            elif kind == "media" and call:
                await call.feed(up(ulaw_to_pcm(base64.b64decode(m["media"]["payload"]))))
            elif kind == "stop":
                break
        if call and call.ended:
            await asyncio.sleep(0.6)                 # the last word is still on its way to the phone
    except Exception as e:                           # hung up, tunnel lost, no audio for 15 s
        log.warning("Twilio stream ended: %r", e)
    finally:
        if call:
            await call.close()
        try:
            await ws.close()                         # nothing follows <Connect>, so Twilio hangs up
        except Exception:
            pass


def main():
    from dotenv import load_dotenv
    load_dotenv()
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=("check", "call"))
    p.add_argument("--to")
    p.add_argument("--csp", default="TST01004")
    p.add_argument("--purpose", default="support")
    p.add_argument("--brain", default="claude-code")
    a = p.parse_args()
    if a.what == "check":
        print("Still missing: " + ", ".join(missing()) if missing() else "Everything is set. Nobody was called.")
        return
    try:
        print(place(a.to or "", a.csp, a.purpose, a.brain))
    except Refused as e:
        raise SystemExit(f"Not called. {e}")


if __name__ == "__main__":
    main()
