"""Step 6 of the demo plan: per-stage time from "caller stops" to "agent speaks", per brain, through the running app.

For each CSP line of use cases A-C the script makes the caller's audio (a male Edge voice, so nothing real is
recorded), then does what the console does:
  silence wait (the console's setting) -> POST api/stt -> POST api/calls/{id}/turn -> POST api/tts (first sentence)
and records each stage. "voice" is the time until the first sentence's audio is ready to play (the console starts
playing it then). Run against the laptop app:

    DEV_MODE=1 uvicorn app.main:app --port 8000      # then
    .venv/bin/python -m evals.latency_stages --brains claude-code,groq --runs 2 --out data/ab/latency.json
"""
import argparse
import asyncio
import json
import statistics
import time

import edge_tts
import httpx

from evals.brain_speed import SCRIPTS

CALLER_VOICE = "hi-IN-MadhurNeural"


async def _speak(text: str) -> bytes:
    out = bytearray()
    async for c in edge_tts.Communicate(text, CALLER_VOICE).stream():
        if c["type"] == "audio":
            out.extend(c["data"])
    return bytes(out)


def sentences(text: str) -> list[str]:
    from app.tts import sentences as split
    return split(text)


def run(base: str, brain: str, case: str, silence_ms: int, audio_cache: dict) -> list[dict]:
    code, direction, purpose, turns, _ = SCRIPTS[case]
    c = httpx.Client(base_url=base, timeout=90)
    csp = c.get("api/console/csps", params={"q": code}).json()["test"][0]
    r = c.post("api/calls", json={"direction": direction, "purpose": purpose, "lang": "hi", "csp_id": csp["id"],
                                  "brain": brain}).json()
    cid = r["call_id"]
    t = time.perf_counter()
    c.post("api/tts", json={"text": sentences(r["reply"])[0], "lang": "hi-IN"})
    greet_ms = (time.perf_counter() - t) * 1000
    time.sleep(5)                                    # the greeting plays; the caller starts answering
    rows = []
    for text in turns:
        audio = audio_cache.get(text) or audio_cache.setdefault(text, asyncio.run(_speak(text)))
        t = time.perf_counter()
        st = c.post("api/stt", files={"audio": ("speech.mp3", audio, "audio/mpeg")}, data={"lang": "hi-IN"})
        stt_ms = (time.perf_counter() - t) * 1000
        heard = st.json().get("text") if st.status_code == 200 else text
        t = time.perf_counter()
        x = c.post(f"api/calls/{cid}/turn", json={"text": heard or text}).json()
        turn_ms = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        first = sentences(x["reply"])[0] if x["reply"] else ""
        if first:
            c.post("api/tts", json={"text": first, "lang": "hi-IN"})
        voice_ms = (time.perf_counter() - t) * 1000 if first else 0
        tu = x.get("turn") or {}
        rows.append({"brain": brain, "case": case, "heard": heard, "said": text, "silence_ms": silence_ms,
                     "stt_ms": round(stt_ms), "turn_ms": round(turn_ms), "brain_ms": tu.get("brain_ms"),
                     "voice_ms": round(voice_ms), "fallback": bool(tu.get("fallback")), "first_sentence": first,
                     "total_ms": round(silence_ms + stt_ms + turn_ms + voice_ms), "greeting_voice_ms": round(greet_ms)})
        # the caller hears the reply before answering (about 120 ms per character of Hindi speech)
        time.sleep(min(8, len(x["reply"]) * 0.06))
        if x.get("ended"):
            break
    if not x.get("ended"):
        c.post(f"api/calls/{cid}/hangup")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000/")
    ap.add_argument("--brains", default="claude-code,groq")
    ap.add_argument("--cases", default="A,B,C")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--silence", type=int, default=800)
    ap.add_argument("--out")
    a = ap.parse_args()
    rows, cache = [], {}
    for b in a.brains.split(","):
        for _ in range(a.runs):
            for case in a.cases.split(","):
                for r in run(a.base, b, case, a.silence, cache):
                    rows.append(r)
                    print(f"{b:12} {case} silence {r['silence_ms']} · STT {r['stt_ms']} · turn {r['turn_ms']} "
                          f"(brain {r['brain_ms']}) · voice {r['voice_ms']} = {r['total_ms']} ms"
                          f"{' FALLBACK' if r['fallback'] else ''} | first: {r['first_sentence'][:40]}", flush=True)
    summary = {}
    for b in a.brains.split(","):
        rs = [r for r in rows if r["brain"] == b]
        if not rs:
            continue
        med = lambda k: round(statistics.median([r[k] or 0 for r in rs]))
        summary[b] = {"turns": len(rs), **{f"median_{k}": med(k) for k in
                                         ("stt_ms", "turn_ms", "brain_ms", "voice_ms", "total_ms")},
                      "worst_total_ms": max(r["total_ms"] for r in rs),
                      "under_3s": f"{sum(r['total_ms'] < 3000 for r in rs)}/{len(rs)}",
                      "fallbacks": sum(r["fallback"] for r in rs)}
    print(json.dumps(summary, indent=1))
    if a.out:
        with open(a.out, "w") as f:
            json.dump({"summary": summary, "rows": rows}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
