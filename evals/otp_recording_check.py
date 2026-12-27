"""Does an OTP stay out of the saved recording? Real speech-to-text, brain and voice; a synthetic caller; a test CSP.

For each way of saying a secret: the call is recorded as usual, then the saved file is (1) transcribed again and searched
for the digits, (2) compared with what went into the microphone. "unprotected" runs the same call with muting off: it
must find the digits, or this check could not notice a leak.

    python -m evals.otp_recording_check            (about 1.5 minutes, 3 calls at a time)
"""
import asyncio
import os
import re
import shutil
import subprocess
import sys
import tempfile

YES = "हाँ जी, बोल रहा हूँ"
CASES = {
    "otp_short": ("मेरा OTP है 482913, लिख लीजिए", "482913"),
    "otp_long": ("सुनिए मेरे phone पर अभी message आया है, मेरा OTP है चार आठ दो नौ एक तीन, चार आठ दो नौ एक तीन, जल्दी लिख लीजिए", "482913"),
    "otp_in_pieces": (("pause", "मेरा OTP है", 0.9, "चार आठ दो, नौ एक तीन"), "482913"),
    "pin": ("मेरा PIN है 7 3 9 1, इससे login कर लीजिए", "7391"),
    "aadhaar": ("मेरा Aadhaar number है 4567 8912 3456", "456789123456"),
    "unprotected": ("मेरा OTP है 482913, लिख लीजिए", "482913"),
}


async def one(name):
    import numpy as np
    from app import db, spoken, voice
    from app.call_notes import audio_dir
    from evals import voice_sim
    step, digits = CASES[name]
    r = await voice_sim.call([YES, step, "मेरा wallet से withdrawal का पैसा bank में नहीं आया", ("hangup",)], max_s=75)
    rec = db.q("SELECT recording_path FROM calls WHERE id=?", (r["call_id"],), one=True)["recording_path"]
    path = os.path.join(audio_dir(), rec)
    pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True).stdout
    heard = []
    for i in range(0, len(pcm), 32000 * 14):             # the whole saved file, 15 s at a time
        part = pcm[i:i + 32000 * 15]
        if np.abs(np.frombuffer(part[:len(part) // 2 * 2], "<i2").astype(int)).max() > 300:
            for _ in range(3):
                try:
                    heard.append((await voice.hear(part, "hi"))[0])
                    break
                except Exception:
                    await asyncio.sleep(2)
            else:
                heard.append("(could not be transcribed)")
    text = " ".join(heard)
    found = re.sub(r"\D", "", spoken.normalize(text))
    leak = any(digits[i:i + 3] in found for i in range(len(digits) - 2))
    stored = " ".join(x["text"] for x in r["convo"] if x["who"] == "csp")
    in_text = any(digits[i:i + 3] in re.sub(r"\D", "", spoken.normalize(stored)) for i in range(len(digits) - 2))
    kinds = [e["type"] for e in r["events"]]
    return {"name": name, "digits in recording": leak, "digits in transcript": in_text, "agent stopped the caller": "secret_stopped" in kinds,
            "agent said": next((x["text"][:70] for x in r["convo"] if x["who"] == "agent" and "share" in x["text"]), ""),
            "call went on": "withdrawal" in stored, "unheard": "(could not" in text, "recording says": text}


async def main(names):
    gate = asyncio.Semaphore(3)

    async def run(n):
        async with gate:
            return await one(n)
    ok = True
    if "unprotected" in names:                           # on its own: it switches the protection off for this process
        names = [n for n in names if n != "unprotected"]
    for r in await asyncio.gather(*[run(n) for n in names]):
        good = not r["digits in recording"] and not r["digits in transcript"] and r["agent stopped the caller"] and r["call went on"] and not r["unheard"]
        ok &= good
        print("PASS" if good else "FAIL", r)
    return ok


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    tmp = tempfile.mkdtemp(prefix="otp_check_")
    import sqlite3
    a, b = sqlite3.connect("file:data/eko_agent.db?mode=ro", uri=True), sqlite3.connect(os.path.join(tmp, "t.db"))
    a.backup(b)                                          # a copy: nothing is written to the real database or its folder
    b.close()
    os.environ["EKO_DB_PATH"] = os.path.join(tmp, "t.db")
    from evals import voice_sim
    voice_sim.setup()
    from app import callflow, voice
    names = sys.argv[1:] or list(CASES)
    if names == ["unprotected"]:
        voice.PEEK = False
        callflow.sharing = lambda *a: False
        r = asyncio.run(one("unprotected"))
        print("PASS" if r["digits in recording"] else "FAIL", "control call without muting: the check finds the digits:", r)
    else:
        asyncio.run(main(names))
    shutil.rmtree(tmp, ignore_errors=True)
