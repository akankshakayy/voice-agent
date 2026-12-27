"""Plan B (phone on loudspeaker next to the laptop): does the agent hear itself?

The agent's own audio is fed back into its ears like a small room would: late, quieter, with reflections. Real
speech-to-text, brain and voice; synthetic caller; test CSP. The same call without echo is the comparison.

    python -m evals.echo_check 0.5      (echo half as loud as the agent; 0 = none)
"""
import asyncio
import os
import sqlite3
import sys
import tempfile


async def go(level):
    import numpy as np
    from app import voice
    from evals import voice_sim
    out = bytearray(b"\0" * int(0.12 * voice.RATE) * 2)      # 120 ms from loudspeaker to microphone
    Real = voice.VoiceCall

    class Room(Real):
        async def _block(self, block):
            n = len(block)
            back = np.frombuffer(bytes(out[:n]).ljust(n, b"\0"), "<i2").astype(np.float32)
            del out[:n]
            self.tail = 0.35 * np.roll(getattr(self, "tail", np.zeros(n // 2)), 60) + back      # reflections
            mixed = np.frombuffer(block, "<i2") + level * self.tail
            before = len(self.agent_audio)
            await super()._block(np.clip(mixed, -32768, 32767).astype("<i2").tobytes())
            out.extend(self.agent_audio[before:])
    voice.VoiceCall = Room
    r = await voice_sim.call(["हाँ जी, बोल रहा हूँ", "मेरा wallet से withdrawal का पैसा bank में नहीं आया", "हाँ, wallet से कट गया",
                              "पच्चीस हज़ार रुपये", ("hangup",)], max_s=75)
    ev = [e for e in r["events"] if e["type"] in ("interrupted", "own_voice", "unclear", "error", "sim", "listening")]
    print(f"echo {level}: caller lines logged {sum(t['who'] == 'csp' for t in r['convo'])} of 4; "
          f"agent cut off by itself {sum(e['type'] == 'interrupted' for e in ev)} times; own voice recognised {sum(e['type'] == 'own_voice' for e in ev)} times")
    for t in r["convo"]:
        print("   ", t["who"], ":", t["text"][:110])
    for e in ev:
        print("      ", {k: str(v)[:90] for k, v in e.items()})


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()
    with tempfile.TemporaryDirectory() as tmp:
        a, b = sqlite3.connect("file:data/eko_agent.db?mode=ro", uri=True), sqlite3.connect(os.path.join(tmp, "t.db"))
        a.backup(b)
        b.close()
        os.environ["EKO_DB_PATH"] = os.path.join(tmp, "t.db")
        from evals import voice_sim
        voice_sim.setup()
        os.environ["EKO_DB_PATH"] = os.path.join(tmp, "t.db")
        asyncio.run(go(float(sys.argv[1]) if len(sys.argv) > 1 else 0.5))
