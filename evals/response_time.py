"""How long the caller waits after they stop talking. One call at a time, nothing else running, real speech services.

    python -m evals.response_time [calls]       (about 1 minute per call; default 4)

"first sound": the first thing heard ("जी।" counts). "real answer": the first word of the actual reply.
"""
import asyncio
import os
import sqlite3
import statistics as st
import subprocess
import sys
import tempfile

YES = "हाँ जी, बोल रहा हूँ"
CALLS = [
    [YES, "मेरा wallet से withdrawal का पैसा bank में नहीं आया", "हाँ, wallet से कट गया", "पच्चीस हज़ार रुपये", "कल सुबह ग्यारह बजे", "हाँ सही है", "नहीं, बस धन्यवाद"],
    [YES, "मेरा login password lock हो गया है", "main ID है", "account locked लिखा है", "नहीं, बस धन्यवाद"],
    [YES, "customer का पैसा कट गया लेकिन cash नहीं मिला", "दो हज़ार रुपये", "आज सुबह दस बजे", "हाँ सही है", "नहीं, और कुछ नहीं"],
    [YES, "मैंने wallet में top-up किया था, balance नहीं दिख रहा", "दस हज़ार रुपये", "आज दोपहर दो बजे", "हाँ सही है", "नहीं, बस धन्यवाद"],
]


def show(name, rows):
    if rows:
        v = lambda k: sorted(r[k] / 1000 for r in rows if r.get(k) is not None)  # noqa: E731
        a, f, s = v("answer_ms"), v("first_sound_ms"), v("stt_ms")
        print(f"{name:34} {len(a):3} turns | real answer: median {st.median(a):.2f} s, 9 of 10 under {a[int(len(a) * .9) - (len(a) % 10 == 0)]:.2f} s, "
              f"under 1.5 s: {sum(x < 1.5 for x in a) * 100 // len(a)}% | first sound median {st.median(f):.2f} s | speech-to-text median {st.median(s):.2f} s")


async def main(n):
    from evals import voice_sim
    rows, errors = [], 0
    for i in range(n):
        r = await voice_sim.call(CALLS[i % len(CALLS)] + [("hangup",)], max_s=110)
        rows += [t for t in r["timing"] if "answer_ms" in t]
        errors += sum(e["type"] in ("error", "sim") for e in r["events"])
    print("network and other errors:", errors)
    show("all turns", rows)
    show("plain answers (no brain)", [r for r in rows if r.get("by") in ("card", "app")])
    show("turns the brain answered", [r for r in rows if r.get("by") not in ("card", "app")])


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    gw = subprocess.run("ip route | awk '/default/{print $3; exit}'", shell=True, capture_output=True, text=True).stdout.strip()
    print("line:", " / ".join(subprocess.run(["ping", "-c", "20", "-i", "0.2", "-q", gw], capture_output=True, text=True).stdout.splitlines()[-2:]))
    with tempfile.TemporaryDirectory() as tmp:
        a, b = sqlite3.connect("file:data/eko_agent.db?mode=ro", uri=True), sqlite3.connect(os.path.join(tmp, "t.db"))
        a.backup(b)
        b.close()
        os.environ["EKO_DB_PATH"] = os.path.join(tmp, "t.db")
        from evals import voice_sim
        voice_sim.setup()
        os.environ["EKO_DB_PATH"] = os.path.join(tmp, "t.db")
        asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 4))
